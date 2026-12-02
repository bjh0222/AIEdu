# 开屏华文行楷字体

这些文件只服务开屏动画，随站点分发，因此手机上无需安装 `STXingkai` 或“华文行楷”。

- 母体：`C:\Windows\Fonts\STXINGKA.TTF`，SHA-256 `7F901DFB0526D542740264FB5BA8DFE483293AD060270D273593E2F04A69D080`，OS/2 `fsType=8`（允许嵌入）。
- `huawen-xingkai-splash.woff`：SHA-256 `1F15D46167516FF08F407D53A431BC3474EEB3A4E4E46465CDCD51B8752A4990`。
- `huawen-xingkai-splash.ttf`：SHA-256 `68CC3E459CFB560B320238235F2A09A465072AB8043680E5057D6AE94ECD3B26`。
- 子集覆盖当前开屏三组文案、`AI Edu`、可见按钮文字和基础 ASCII；网页通过 `AI Edu HuaWenXingKai` 加载 WOFF，TTF 仅作兼容回退。
- 如修改开屏文案，必须重新生成子集并验证新增字符的 cmap 覆盖；否则缺失字形会回退到其他字体。