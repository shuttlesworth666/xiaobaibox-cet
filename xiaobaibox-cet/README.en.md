# CET-4 and CET-6 Practice

[简体中文](README.md) · [Live site](https://xiaobaibox.cn/tools/cet/)

A static practice tool for the College English Test at Bands 4 and 6. It includes practice and mock exam modes, section-by-section and long-page layouts, automatic scoring for objective questions, answer explanations, listening transcripts, and a vocabulary notebook stored in your browser.

The release includes one original text-based sample per band. Each contains 55 objective questions, a writing task, a translation task, and a listening transcript. You can import a local recording in Settings to try the player. A custom paper can sync its transcript to audio using timestamps.

## Run locally

From the project root, run the following command and open the local page. The release includes its compiled styles and sample data.

```bash
python -m http.server 8000 --bind 127.0.0.1
```

[Open the local practice page](http://127.0.0.1:8000/)

## Publish or customize

For GitHub Pages, place the project files, including `.nojekyll`, at the root of the `main` branch. In **Settings → Pages**, choose **Deploy from a branch**, then `main` and `/(root)`. [GitHub Pages documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)

Use the included JSON files as templates or generate papers from your own materials with the scripts. The format and batch import commands are documented in Chinese. [Paper format and import guide](docs/paper-format.md)

The source code and included original samples are available under the [MIT License](LICENSE). See the [third-party notices](THIRD_PARTY_NOTICES) for bundled dependencies.
