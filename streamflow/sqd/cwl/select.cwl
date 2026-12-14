cwlVersion: v1.2
class: CommandLineTool
baseCommand:
- /workspace/qfw-container-base/streamflow-sqd/application/bin/python
- select_walkers.py
requirements:
  InitialWorkDirRequirement:
    listing:
    - entryname: select_walkers.py
      entry:
        $include: scripts/select_walkers.py
    - entryname: sqd_io.py
      entry:
        $include: scripts/sqd_io.py
inputs:
  state:
    type: File
    inputBinding:
      prefix: --state
  results:
    type: Directory[]
    inputBinding:
      prefix: --results
outputs:
  next_state: File
  iteration_number: int
stdout: stage.out
stderr: stage.err
