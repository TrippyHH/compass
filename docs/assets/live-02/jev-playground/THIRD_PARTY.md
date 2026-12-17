# 第三方依赖与组件来源

运行和开发依赖的精确版本登记在 `package.json` 与 `package-lock.json`，安装产物不提交。

`src/components/ui/` 为 shadcn/ui 组件的本地编辑源，由官方 CLI **4.23.0** 于 2026-10-29 导入；后续只维护这份源，不自动追随远程 registry。项目修改包括统一 Material Symbols、中文操作、触控尺寸、Progress value 与本地 cn 映射。来源：https://ui.shadcn.com 与 https://github.com/shadcn-ui/ui 。以下保留原 MIT 许可。

原应用证据图片的来源和权利继续见 `images/README.md` 及课次研究登记；API 下载附件保留用户原始内容。ReactBits 仅参考 reveal 交互机制，未复制其代码。Google Material Symbols Rounded 使用 Google Fonts CSS API 提供的十个图标子集，保存在 `src/material-symbols-rounded.ttf`，按 Apache 2.0 分发，许可见 `public/ICON-LICENSE.txt`。

MIT License

Copyright (c) 2023 shadcn

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
