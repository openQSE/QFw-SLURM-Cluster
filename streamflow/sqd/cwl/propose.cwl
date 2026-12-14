cwlVersion: v1.2
class: CommandLineTool
baseCommand:
- /workspace/qfw-container-base/streamflow-sqd/application/bin/python
- propose.py
requirements:
  InitialWorkDirRequirement:
    listing:
    - entryname: propose.py
      entry:
        $include: scripts/propose.py
    - entryname: sqd_io.py
      entry:
        $include: scripts/sqd_io.py
inputs:
  problem:
    type: Directory
    inputBinding:
      prefix: --problem
  state:
    type: File
    inputBinding:
      prefix: --state
outputs:
  requests: Directory[]
stdout: stage.out
stderr: stage.err
