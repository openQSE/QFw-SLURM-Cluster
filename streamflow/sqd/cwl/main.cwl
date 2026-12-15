cwlVersion: v1.2
$namespaces:
  cwltool: http://commonwl.org/cwltool#
class: Workflow
requirements:
  SubworkflowFeatureRequirement: {}
  InlineJavascriptRequirement: {}
  EnvVarRequirement:
    envDef:
      QFW_SHARED_ROOT: /workspace/qfw-container-base
      OMP_NUM_THREADS: '1'
      OPENBLAS_NUM_THREADS: '1'
      MKL_NUM_THREADS: '1'
inputs:
  fcidump: File
  config: File
  sampler: File
  solver: File
  iterations: int
outputs:
  result:
    type: File?
    outputSource: iteration/next_state
steps:
  prepare:
    run: prepare.cwl
    in:
      fcidump: fcidump
      config: config
    out:
    - problem
    - state
  iteration:
    run: iteration.cwl
    in:
      problem: prepare/problem
      state: prepare/state
      sampler: sampler
      solver: solver
      iterations: iterations
      completed_iterations:
        default: 0
    out:
    - next_state
    - iteration_number
    requirements:
      cwltool:Loop:
        loopWhen: $(inputs.completed_iterations < inputs.iterations)
        loop:
          state: next_state
          completed_iterations: iteration_number
        outputMethod: last
