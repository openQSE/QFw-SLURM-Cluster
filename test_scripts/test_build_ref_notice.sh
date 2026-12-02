#!/bin/bash
# do_build.sh names every source ref that is not the checkout's default before
# it builds from it, and says nothing when all three are the defaults.
# qfw-install.env keeps the refs do_configure.sh wrote, also after a git pull
# that moves a default, so without the note a build uses the old ref unseen.
# Copies of do_configure.sh and do_build.sh run here against stand-ins for
# docker and git: nothing is built and nothing is fetched.

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
temporary="$(mktemp -d)"
trap 'rm -rf "${temporary}"' EXIT

fail() {
	echo "test_build_ref_notice: $*" >&2
	exit 1
}

cp "${repo_dir}/do_configure.sh" "${repo_dir}/do_build.sh" "${temporary}/"
env_file="${temporary}/qfw-install.env"
out="${temporary}/out.log"
err="${temporary}/err.log"
other_ref=1111111111111111111111111111111111111111
unset QFW_REF QFW_SLURM_REF MQT_CORE_REF

export DOCKER_LOG="${temporary}/docker.log"
docker() { printf '%s\n' "$@" >"${DOCKER_LOG}"; }
git() { printf '%s\trefs/heads/stand-in\n' 2222222222222222222222222222222222222222; }
export -f docker git

default_of() {
	sed -n "s/^DEFAULT_$1=\"\(.*\)\"\$/\1/p" "${temporary}/do_configure.sh"
}
qfw_default="$(default_of QFW_REF)"
qfw_slurm_default="$(default_of QFW_SLURM_REF)"
mqt_default="$(default_of MQT_CORE_REF)"
[ -n "${qfw_default}" ] && [ -n "${qfw_slurm_default}" ] && [ -n "${mqt_default}" ] ||
	fail "do_configure.sh does not name the three default refs"

configure() {
	bash "${temporary}/do_configure.sh" --prefix "${temporary}/workspace" "$@" \
		>"${temporary}/configure.log"
}

# What an older checkout's do_configure.sh left in the file.
leave_ref() {
	sed "s|^$1=.*|$1=$2|" "${env_file}" >"${env_file}.new"
	mv "${env_file}.new" "${env_file}"
}

build() {
	bash "${temporary}/do_build.sh" "$@" >"${out}" 2>"${err}" ||
		fail "do_build.sh $* failed: $(cat "${err}")"
	if grep -q '^NOTE' "${out}"; then
		fail "do_build.sh $*: the note is on standard output"
	fi
}

silent() {
	if grep -q '^NOTE' "${err}"; then
		fail "$1: expected no note, got: $(cat "${err}")"
	fi
}

noted() {
	grep -Fxq "  $2" "${err}" || fail "$1: no line '$2' in: $(cat "${err}")"
}

unnoted() {
	if grep -q "^  $2=" "${err}"; then
		fail "$1: $2 is the default and is named: $(cat "${err}")"
	fi
}

# The defaults of this checkout: nothing to say, for a dry run and a build.
configure
build --dry-run
silent "defaults, dry run"
build
silent "defaults, build"
grep -Fxq "QFW_REF=${qfw_default}" "${DOCKER_LOG}" ||
	fail "defaults: the build did not use QFW_REF=${qfw_default}"

# Refs left by an older checkout: both are named with their defaults, and the
# build still uses them. The note is not a refusal.
leave_ref QFW_REF main
leave_ref MQT_CORE_REF "${other_ref}"
for mode in --dry-run ""; do
	# shellcheck disable=SC2086
	build ${mode}
	noted "left-over refs ${mode}" \
		"QFW_REF=main from qfw-install.env (default: ${qfw_default})"
	noted "left-over refs ${mode}" \
		"MQT_CORE_REF=${other_ref} from qfw-install.env (default: ${mqt_default})"
	unnoted "left-over refs ${mode}" QFW_SLURM_REF
	grep -Fq "rerun" "${err}" && grep -Fq "./do_configure.sh" "${err}" ||
		fail "left-over refs ${mode}: the note does not say how to take the defaults"
done
grep -Fxq "QFW_REF=main" "${DOCKER_LOG}" ||
	fail "left-over refs: the build did not use the ref in qfw-install.env"
build --dry-run
grep -Fq -- "--build-arg QFW_REF=main " "${out}" ||
	fail "left-over refs: the dry run does not show the ref in qfw-install.env"

# A ref chosen with do_configure.sh is named too, and only that one.
configure --qfw-slurm-ref v9.9.9
build --dry-run
noted "chosen ref" \
	"QFW_SLURM_REF=v9.9.9 from qfw-install.env (default: ${qfw_slurm_default})"
unnoted "chosen ref" QFW_REF
unnoted "chosen ref" MQT_CORE_REF

# A ref the file does not hold comes from the environment, and the note says
# so. It then has nothing to say about the file.
configure
sed '/^MQT_CORE_REF=/d' "${env_file}" >"${env_file}.new"
mv "${env_file}.new" "${env_file}"
MQT_CORE_REF="${other_ref}" build --dry-run
noted "environment ref" \
	"MQT_CORE_REF=${other_ref} from the environment (default: ${mqt_default})"
if grep -Fq "do_configure.sh" "${err}"; then
	fail "environment ref: the note blames qfw-install.env: $(cat "${err}")"
fi

echo "Build ref notes passed: defaults, left-over refs, a chosen ref, a ref from the environment"
