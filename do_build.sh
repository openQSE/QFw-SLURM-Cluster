#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/qfw-install.env"
# The refs this checkout builds when qfw-install.env names none. They are the
# DEFAULT_* refs of do_configure.sh and move with them.
DEFAULT_QFW_REF="94256a27fd7244a5961b8abe29e33aae1a7ebe30"
DEFAULT_QFW_SLURM_REF="main"
DEFAULT_MQT_CORE_REF="020cb98c2acb4d62a15193f09e1ec6774460c867"

usage() {
    cat <<EOF
Usage: $(basename "$0") [--dry-run] [--force] [--no-cache]

Build the configured container image. If ${ENV_FILE} does not exist yet,
run ./do_configure.sh first with its default settings.

Options:
  --dry-run   Print the install/bootstrap and docker build steps without running them
  --force     Stop and remove the current compose stack, then rebuild with --no-cache
  --no-cache  Rebuild every image layer without removing containers or named volumes
EOF
}

DRY_RUN=false
FORCE=false
NO_CACHE=false

while [ "$#" -gt 0 ]; do
    case "$1" in
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --force)
            FORCE=true
            NO_CACHE=true
            shift
            ;;
        --no-cache)
            NO_CACHE=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

# qfw-install.env keeps the refs do_configure.sh wrote, and a ref there wins
# over this checkout's default. A git pull that moves a default leaves the file
# as it was, so the next build would use the old ref without a word. Name every
# ref that is not the default before the image is built from it. A ref chosen
# on purpose reads as confirmed. One left behind is seen in time.
report_ref_choices() {
    local name default_name origin
    local chosen=""
    local from_file=false
    local env_file_name

    env_file_name="$(basename "${ENV_FILE}")"
    for name in QFW_REF QFW_SLURM_REF MQT_CORE_REF; do
        default_name="DEFAULT_${name}"
        if [ "${!name}" = "${!default_name}" ]; then
            continue
        fi
        if grep -q "^${name}=" "${ENV_FILE}"; then
            origin="${env_file_name}"
            from_file=true
        else
            origin="the environment"
        fi
        chosen+="  ${name}=${!name} from ${origin} (default: ${!default_name})"$'\n'
    done
    if [ -z "${chosen}" ]; then
        return
    fi
    printf 'NOTE: this build does not use the default of this checkout for:\n%s' \
        "${chosen}" >&2
    if ${from_file}; then
        cat >&2 <<EOF
do_configure.sh wrote ${env_file_name}, and a later git pull does not
change it. If a ref above is not the one chosen for this build, rerun
./do_configure.sh with your options.
EOF
    fi
}

if [ ! -f "${ENV_FILE}" ]; then
    if ${DRY_RUN}; then
        echo "Would run:"
        echo "  ./do_configure.sh"
    else
        echo "Missing ${ENV_FILE}. Running ./do_configure.sh with defaults."
        "${SCRIPT_DIR}/do_configure.sh"
    fi
fi

if ${FORCE}; then
    if ${DRY_RUN}; then
        echo "Would run:"
        echo "  ./do_stop.sh delete"
    else
        "${SCRIPT_DIR}/do_stop.sh" delete
    fi
fi

if ${DRY_RUN}; then
    if [ -f "${ENV_FILE}" ]; then
        set -a
        source "${ENV_FILE}"
        set +a
        QFW_BUILD_JOBS="${QFW_BUILD_JOBS:-4}"
        QFW_REPOSITORY="${QFW_REPOSITORY:-https://github.com/openQSE/QFw.git}"
        QFW_REF="${QFW_REF:-${DEFAULT_QFW_REF}}"
        QFW_SLURM_REPOSITORY="${QFW_SLURM_REPOSITORY:-https://github.com/openQSE/qfw-slurm.git}"
        QFW_SLURM_REF="${QFW_SLURM_REF:-${DEFAULT_QFW_SLURM_REF}}"
        MQT_CORE_REPOSITORY="${MQT_CORE_REPOSITORY:-https://github.com/munich-quantum-toolkit/core.git}"
        MQT_CORE_REF="${MQT_CORE_REF:-${DEFAULT_MQT_CORE_REF}}"
        report_ref_choices
        echo "Would run:"
        if ${NO_CACHE}; then
            echo "  docker build \\"
            echo "    --no-cache \\"
        else
            echo "  docker build \\"
        fi
        echo "    -t ${IMAGE_NAME}:${IMAGE_TAG} \\"
        echo "    --build-arg SLURM_TAG=${SLURM_TAG} \\"
        echo "    --build-arg QFW_BUILD_JOBS=${QFW_BUILD_JOBS} \\"
        echo "    --build-arg QFW_REPOSITORY=${QFW_REPOSITORY} \\"
        echo "    --build-arg QFW_REF=${QFW_REF} \\"
        echo "    --build-arg QFW_SLURM_REPOSITORY=${QFW_SLURM_REPOSITORY} \\"
        echo "    --build-arg QFW_SLURM_REF=${QFW_SLURM_REF} \\"
        echo "    --build-arg MQT_CORE_REPOSITORY=${MQT_CORE_REPOSITORY} \\"
        echo "    --build-arg MQT_CORE_REF=${MQT_CORE_REF} \\"
        echo "    --build-arg QFW_WITH_QRMI_NATIVE=${QFW_WITH_QRMI_NATIVE:-1} \\"
        echo "    --build-arg QFW_WITH_TNQVM=${QFW_WITH_TNQVM:-1} \\"
        echo "    --build-arg QFW_WITH_MQT_CC=${QFW_WITH_MQT_CC:-1} \\"
        echo "    --build-arg QFW_WITH_COMPSS=${QFW_WITH_COMPSS:-0} \\"
        echo "    --build-arg QFW_WITH_COMPSS_TRACING=${QFW_WITH_COMPSS_TRACING:-0} \\"
        echo "    --build-arg COMPSS_URL=${COMPSS_URL:-} \\"
        echo "    ${SCRIPT_DIR}"
    else
        cat <<EOF
Dry run only. ${ENV_FILE} does not exist yet, so the final image values would
come from ./do_configure.sh defaults unless you create the file first.
EOF
    fi
    exit 0
fi

set -a
source "${ENV_FILE}"
set +a

QFW_BUILD_JOBS="${QFW_BUILD_JOBS:-4}"
QFW_REPOSITORY="${QFW_REPOSITORY:-https://github.com/openQSE/QFw.git}"
QFW_REF="${QFW_REF:-${DEFAULT_QFW_REF}}"
QFW_SLURM_REPOSITORY="${QFW_SLURM_REPOSITORY:-https://github.com/openQSE/qfw-slurm.git}"
QFW_SLURM_REF="${QFW_SLURM_REF:-${DEFAULT_QFW_SLURM_REF}}"
MQT_CORE_REPOSITORY="${MQT_CORE_REPOSITORY:-https://github.com/munich-quantum-toolkit/core.git}"
MQT_CORE_REF="${MQT_CORE_REF:-${DEFAULT_MQT_CORE_REF}}"
QFW_WITH_QRMI_NATIVE="${QFW_WITH_QRMI_NATIVE:-1}"
QFW_WITH_TNQVM="${QFW_WITH_TNQVM:-1}"
QFW_WITH_MQT_CC="${QFW_WITH_MQT_CC:-1}"
QFW_WITH_COMPSS="${QFW_WITH_COMPSS:-0}"
QFW_WITH_COMPSS_TRACING="${QFW_WITH_COMPSS_TRACING:-0}"

resolve_remote_ref() {
    local repository="$1"
    local ref="$2"
    local revision

    if [[ "${ref}" =~ ^[0-9a-fA-F]{40}$ ]]; then
        printf '%s\n' "${ref}"
        return
    fi
    revision="$(git ls-remote "${repository}" "refs/tags/${ref}^{}" |
        awk 'NR == 1 { print $1 }')"
    if [ -n "${revision}" ]; then
        printf '%s\n' "${revision}"
        return
    fi
    if [[ "${ref}" == refs/tags/* ]]; then
        revision="$(git ls-remote "${repository}" "${ref}^{}" |
            awk 'NR == 1 { print $1 }')"
        if [ -n "${revision}" ]; then
            printf '%s\n' "${revision}"
            return
        fi
    fi
    revision="$(git ls-remote "${repository}" "${ref}" |
        awk 'NR == 1 { print $1 }')"
    if [ -z "${revision}" ]; then
        echo "Unable to resolve ${ref} from ${repository}" >&2
        exit 1
    fi
    printf '%s\n' "${revision}"
}

report_ref_choices

QFW_SOURCE_REVISION="$(resolve_remote_ref "${QFW_REPOSITORY}" "${QFW_REF}")"
QFW_SLURM_SOURCE_REVISION="$(
    resolve_remote_ref "${QFW_SLURM_REPOSITORY}" "${QFW_SLURM_REF}"
)"
MQT_CORE_SOURCE_REVISION="$(resolve_remote_ref "${MQT_CORE_REPOSITORY}" "${MQT_CORE_REF}")"

echo "Building ${IMAGE_NAME}:${IMAGE_TAG} with SLURM_TAG=${SLURM_TAG}"
echo "Building image-contained QFw with QFW_BUILD_JOBS=${QFW_BUILD_JOBS}"
echo "Using QFw ${QFW_REF} from ${QFW_REPOSITORY}"
echo "Resolved QFw revision ${QFW_SOURCE_REVISION}"
echo "Using qfw-slurm ${QFW_SLURM_REF} from ${QFW_SLURM_REPOSITORY}"
echo "Resolved qfw-slurm revision ${QFW_SLURM_SOURCE_REVISION}"
echo "Using MQT Core ${MQT_CORE_REF} from ${MQT_CORE_REPOSITORY}"
echo "Resolved MQT Core revision ${MQT_CORE_SOURCE_REVISION}"
echo "Optional components: QRMI native=${QFW_WITH_QRMI_NATIVE}" \
    "TNQVM=${QFW_WITH_TNQVM} MQT compiler=${QFW_WITH_MQT_CC}" \
    "COMPSs=${QFW_WITH_COMPSS} COMPSs tracing=${QFW_WITH_COMPSS_TRACING}"

if ${NO_CACHE}; then
    docker build \
        --no-cache \
        -t "${IMAGE_NAME}:${IMAGE_TAG}" \
        --build-arg "SLURM_TAG=${SLURM_TAG}" \
        --build-arg "QFW_BUILD_JOBS=${QFW_BUILD_JOBS}" \
        --build-arg "QFW_REPOSITORY=${QFW_REPOSITORY}" \
        --build-arg "QFW_REF=${QFW_REF}" \
        --build-arg "QFW_SOURCE_REVISION=${QFW_SOURCE_REVISION}" \
        --build-arg "QFW_SLURM_REPOSITORY=${QFW_SLURM_REPOSITORY}" \
        --build-arg "QFW_SLURM_REF=${QFW_SLURM_REF}" \
        --build-arg "QFW_SLURM_SOURCE_REVISION=${QFW_SLURM_SOURCE_REVISION}" \
        --build-arg "MQT_CORE_REPOSITORY=${MQT_CORE_REPOSITORY}" \
        --build-arg "MQT_CORE_REF=${MQT_CORE_REF}" \
        --build-arg "MQT_CORE_SOURCE_REVISION=${MQT_CORE_SOURCE_REVISION}" \
        --build-arg "QFW_WITH_QRMI_NATIVE=${QFW_WITH_QRMI_NATIVE}" \
        --build-arg "QFW_WITH_TNQVM=${QFW_WITH_TNQVM}" \
        --build-arg "QFW_WITH_MQT_CC=${QFW_WITH_MQT_CC}" \
        --build-arg "QFW_WITH_COMPSS=${QFW_WITH_COMPSS}" \
        --build-arg "QFW_WITH_COMPSS_TRACING=${QFW_WITH_COMPSS_TRACING}" \
        --build-arg "COMPSS_URL=${COMPSS_URL:-}" \
        "${SCRIPT_DIR}"
else
    docker build \
        -t "${IMAGE_NAME}:${IMAGE_TAG}" \
        --build-arg "SLURM_TAG=${SLURM_TAG}" \
        --build-arg "QFW_BUILD_JOBS=${QFW_BUILD_JOBS}" \
        --build-arg "QFW_REPOSITORY=${QFW_REPOSITORY}" \
        --build-arg "QFW_REF=${QFW_REF}" \
        --build-arg "QFW_SOURCE_REVISION=${QFW_SOURCE_REVISION}" \
        --build-arg "QFW_SLURM_REPOSITORY=${QFW_SLURM_REPOSITORY}" \
        --build-arg "QFW_SLURM_REF=${QFW_SLURM_REF}" \
        --build-arg "QFW_SLURM_SOURCE_REVISION=${QFW_SLURM_SOURCE_REVISION}" \
        --build-arg "MQT_CORE_REPOSITORY=${MQT_CORE_REPOSITORY}" \
        --build-arg "MQT_CORE_REF=${MQT_CORE_REF}" \
        --build-arg "MQT_CORE_SOURCE_REVISION=${MQT_CORE_SOURCE_REVISION}" \
        --build-arg "QFW_WITH_QRMI_NATIVE=${QFW_WITH_QRMI_NATIVE}" \
        --build-arg "QFW_WITH_TNQVM=${QFW_WITH_TNQVM}" \
        --build-arg "QFW_WITH_MQT_CC=${QFW_WITH_MQT_CC}" \
        --build-arg "QFW_WITH_COMPSS=${QFW_WITH_COMPSS}" \
        --build-arg "QFW_WITH_COMPSS_TRACING=${QFW_WITH_COMPSS_TRACING}" \
        --build-arg "COMPSS_URL=${COMPSS_URL:-}" \
        "${SCRIPT_DIR}"
fi
