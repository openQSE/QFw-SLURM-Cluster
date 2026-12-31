cwlVersion: v1.2
class: CommandLineTool
baseCommand:
- /workspace/qfw-container-base/streamflow-sqd/application/bin/python
- solve.py
requirements:
  InitialWorkDirRequirement:
    listing:
    - entryname: solve.py
      entry:
        $include: scripts/solve.py
    - entryname: sqd_io.py
      entry:
        $include: scripts/sqd_io.py
inputs:
  problem:
    type: Directory
    inputBinding:
      prefix: --problem
  samples:
    type: Directory
    inputBinding:
      prefix: --samples
  solver:
    type: File
    inputBinding:
      prefix: --solver
outputs:
  results: Directory
stdout: stage.out
stderr: stage.err
