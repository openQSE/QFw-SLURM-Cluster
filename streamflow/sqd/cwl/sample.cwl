cwlVersion: v1.2
class: CommandLineTool
baseCommand:
- /workspace/qfw-container-base/streamflow-sqd/application/bin/python
- sample.py
requirements:
  InitialWorkDirRequirement:
    listing:
    - entryname: sample.py
      entry:
        $include: scripts/sample.py
    - entryname: sqd_io.py
      entry:
        $include: scripts/sqd_io.py
    - class: File
      location: ../sample.sh
inputs:
  request:
    type: Directory
    inputBinding:
      prefix: --request
  sampler:
    type: File
    inputBinding:
      prefix: --sampler
outputs:
  samples: Directory
stdout: stage.out
stderr: stage.err
