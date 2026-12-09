# Installing and Using Pandoc

## Installation

To install Pandoc, run the following command:

- Linux

```bash
sudo apt install pandoc texlive texlive-latex-base
```

- Windows

```bash
choco install pandoc
choco install typst --confirm
```

- macOS: `pandoc` and `typst` are both in the brew list in
  `app_lists/base_app_lists.yaml`, installed by `scripts/install_mac_apps.sh`.

## Usage

To convert a Markdown file to a PDF file, run the following command:

- Linux

```bash
pandoc filename.md -o filename.pdf
```

- Windows and macOS

```bash
pandoc filename.md -o filename.pdf --pdf-engine=typst
```
