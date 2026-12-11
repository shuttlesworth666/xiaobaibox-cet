# 四六级真题训练系统

[English](README.en.md) · [在线训练](https://xiaobaibox.cn/tools/cet/) · [书记员打字训练系统](https://github.com/shuttlesworth666/xiaobaibox-typing)

小白百宝箱的大学英语四六级训练工具。打开即用，支持日常练习和模拟考试，可以按四级、六级切换试卷，选择分块或长页面作答。应用由静态 HTML、CSS 和 JSON 组成，可以部署到 GitHub Pages 或其他静态站点。

## 功能

- 听力、选词填空、段落匹配、仔细阅读、写作和翻译练习。交卷后查看客观题成绩、答案和解析。
- 听力原文位于进度条下方。题库带有录音和时间戳时，原文随播放进度高亮。
- 划词查词和生词本。生词保存在当前站点的浏览器本地存储中，由使用者管理。
- 公开版附四级和六级原创文字示例各一套，每套 55 道客观题，另有写作、翻译和听力原文。可在设置中导入本地录音试用播放器。原文同步需要题库中提供对应录音的时间戳。

## 本地运行

解压后进入 `xiaobaibox-cet` 目录，在其中运行以下命令。

```bash
python -m http.server 8000 --bind 127.0.0.1
```

打开 [本地训练页面](http://127.0.0.1:8000/)。HTML、样式和示例数据均随项目提供。Python 仅用于本地静态预览和题库工具。

## 发布到 GitHub Pages

1. 在 GitHub 创建 `xiaobaibox-cet` 仓库，将解压后的目录内容放到 `main` 分支根目录，包括 `.nojekyll`。
2. 打开仓库的 **Settings → Pages**，将来源设为 **Deploy from a branch**，选择 `main` 和 `/(root)`，然后保存。
3. 部署完成后，从 Pages 设置页打开生成的网站。页面的题库和样式路径兼容仓库子路径。

具体步骤参见 [GitHub Pages 官方文档](https://docs.github.com/zh/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)。

## 自定义题库

`data/papers/index.json` 是试卷索引，每套试卷对应一份 JSON。可以复制示例手工录入，也可以使用 Python 工具从自有 PDF 和录音批量生成题库。公开包提供原创示例、解析脚本和校验脚本。公开发布自己的题库前，请确认对题目、解析和录音拥有相应的分发权。[题库格式与批量导入](docs/paper-format.md)

校验随包提供的示例题库。

```bash
python scripts/validate_cet.py . --expected 2
```

如需重新生成已提交的 Tailwind CSS 样式，在项目根目录运行以下命令。

```bash
npx tailwindcss@3.4.17 -i src/tailwind.css --content index.html -o assets/tailwind.css --minify
```

## 许可

项目代码和随附的原创示例采用 [MIT 许可证](LICENSE)。第三方组件的许可见 [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)。
