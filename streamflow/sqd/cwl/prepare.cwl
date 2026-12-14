cwlVersion: v1.2
class: CommandLineTool
baseCommand:
- /workspace/qfw-container-base/streamflow-sqd/application/bin/python
- prepare.py
requirements:
  InitialWorkDirRequirement:
    listing:
    - entryname: prepare.py
      entry:
        $include: scripts/prepare.py
    - entryname: sqd_io.py
      entry:
        $include: scripts/sqd_io.py
inputs:
  fcidump:
    type: File
    inputBinding:
      prefix: --fcidump
  config:
    type: File
    inputBinding:
      prefix: --config
outputs:
  problem: Directory
  state: File
stdout: stage.out
stderr: stage.err
