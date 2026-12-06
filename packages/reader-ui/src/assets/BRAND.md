# Reader 品牌资产

- 母版：`reader-brand.png`
- 尺寸：512 × 512 RGBA
- 来源：2026-12-06 用户提供并确认替换的 Reader 品牌图标
- SHA-256：`5D3E9980E87F7095FFC8DD3400B641D360C2FF64BAE622A6D5C8B795E1B570A6`

母版用于书架品牌标记、Web favicon、Tauri 桌面图标、Android 图标和 iOS AppIcon。开屏动画不使用该母版：按用户 2026-12-06 裁定，继续使用原 AI Edu 三组山水动画与旧 AI Edu 标识。平台尺寸由根目录 `scripts/generate_reader_brand_assets.py` 生成；不要手工编辑派生尺寸，替换母版后重跑生成器。

Android 自适应图标使用从母版提取的白色标识叠加同色渐变背景；iOS AppIcon 使用不透明蓝色渐变底，避免透明角在商店校验或系统合成中出现异常。

设计定稿 `设计/品牌视觉/logo定稿/ai-edu-reader.png` 与应用母版在 512 × 512 逐像素比较为 0 差异；由于 PNG 编码/元数据不同，文件级 SHA-256 不同，不能把两个 SHA 当成同一文件身份。
