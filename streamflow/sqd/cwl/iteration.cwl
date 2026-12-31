cwlVersion: v1.2
class: Workflow
requirements:
  ScatterFeatureRequirement: {}
  SubworkflowFeatureRequirement: {}
inputs:
  problem: Directory
  state: File
  sampler: File
  solver: File
  iterations: int
  completed_iterations: int
outputs:
  next_state:
    type: File
    outputSource: select/next_state
  iteration_number:
    type: int
    outputSource: select/iteration_number
steps:
  propose:
    run: propose.cwl
    in:
      problem: problem
      state: state
    out:
    - requests
  evaluate:
    run: walker.cwl
    scatter: request
    in:
      request: propose/requests
      problem: problem
      sampler: sampler
      solver: solver
    out:
    - results
  select:
    run: select.cwl
    in:
      state: state
      results: evaluate/results
    out:
    - next_state
    - iteration_number
