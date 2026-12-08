# Architecture

- **ANAE Core** owns graph edits, validation, revisions, and command results.
- **SoundGraph** describes nodes, connections, parameters, automation, and output.
- **Studio** is the browser workbench for editing, previewing, and exporting sounds.
- **Rendering** uses the Web Audio implementation in the browser baseline.

The public contracts describe the graph and its interfaces. The roadmap covers the Python authoring layer and native audio execution.

[Public contracts](contracts/README.md) · [Roadmap](ROADMAP.md)
