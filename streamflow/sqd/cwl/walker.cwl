cwlVersion: v1.2
class: Workflow
inputs:
  request: Directory
  problem: Directory
  sampler: File
  solver: File
outputs:
  results:
    type: Directory
    outputSource: solve/results
steps:
  sample:
    run: sample.cwl
    in:
      request: request
      sampler: sampler
    out:
    - samples
  solve:
    run: solve.cwl
    in:
      problem: problem
      samples: sample/samples
      solver: solver
    out:
    - results
