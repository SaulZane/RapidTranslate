# RapidTranslate

将英文报刊、书籍和文档翻译为简体中文，尽量保留原来的版面和文件格式。支持 **PDF、DOCX、EPUB、AZW3、MOBI**，提供 Windows 图形界面和 Python 命令行。

**[下载 Windows x64 版 v1.3.3](https://github.com/SaulZane/RapidTranslate/releases/download/v1.3.3/RapidTranslate-v1.3.3-windows.exe)** · [版本说明](https://github.com/SaulZane/RapidTranslate/releases/tag/v1.3.3) · [SHA-256 校验文件](https://github.com/SaulZane/RapidTranslate/releases/download/v1.3.3/SHA256SUMS.txt)

[快速上手](#快速上手) · [报纸翻译](#报纸翻译) · [AI 复核](#ai-复核) · [断点续译](#异常处理与断点续译) · [从源码启动](#从源码启动) · [命令行](#命令行) · [测试与构建](#测试与构建)

> **联网与隐私**：主翻译使用 Index-Translate 在线接口，无需填写密钥。AI 复核默认关闭，启用后会额外把疑点段落的原文、译文和疑点类型发送给 OpenRouter 及模型提供商。不要提交敏感或无权处理的材料。本项目不是接口提供方的官方客户端。

## v1.3.3 修正

- **减少误报的复核疑点**：「数字不符」现在能识别 `per cent` ↔ `%`、`5.25am` ↔ `5点25分`，译文正确的百分比和时间不再占用复核额度。

## v1.3.2 修正

- **AI 复核额度改为每页计算**：每页最多复核 1–5 段（默认 3），由用户选择。某页疑点超过额度时，先复核数字不符的段落，再按疑点数量和字号压缩程度排序，其余记录为「超出本页上限」。前几页不再占用后面页的额度。

## v1.3.1 修正

- 杂志转版断词合译失败后，按原段回退翻译。两段均成功就正常完成，只有实际缺失的片段才需要续译。
- 同一轮已发出的请求即使相隔数秒才返回 504，也只降低一次并发。降速后发出的新请求若继续超时，仍会再次降速。该机制也适用于 DOCX、EPUB、AZW3 和 MOBI 的主翻译请求。

## v1.3 更新

- **按页流水线**：开启 OCR 和 AI 复核后，第 1 页复核时，第 2 页可以翻译，第 3 页可以识别。扫描页、文字页和缓存页按文件顺序进入同一队列。最多 4 页在翻译和复核队列中等待或处理，最后按原页序统一排版。
- **长段先切再发**：PDF 段落模式每批最多 480 个正文字符、6 个片段。长段优先在句末切开，其次在空白处切开，连续长串才按长度切。译文按原顺序拼回同一段。收到 504 后短暂停发、降低并发，成功后逐步恢复。
- **避免重复提交**：排版复用每页初译和已采纳的复核结果。杂志转版断词先留到配对时再译。混合 PDF 只开 OCR 时，仅把剩余文字页单独交给 BabelDOC。
- **进度可核对**：日志区分页码、初译、复核和排版，显示流水线每页主翻译请求数以及段落模式的 504 总数。开启段落优化时，个别片段失败也会保留进度，可继续补译。

## 快速上手

下载 `RapidTranslate-v1.3.3-windows.exe`，放在有写入权限的文件夹中。图形界面无需单独安装 Python。GitHub 的 **Source code** 是源码，不是可执行程序。窗口标题应显示 `RapidTranslate v1.3.3`。

| 要翻译的文件 | 首次使用前准备 |
| --- | --- |
| EPUB、整本 DOCX | 直接运行 EXE，确保系统有可用的中文字体 |
| PDF | 安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，确认新开的 PowerShell 能执行 `uv --version`，再启动程序。首次处理 PDF 时自动配置 Python 3.12 和 BabelDOC |
| 扫描 PDF | 在 PDF 环境基础上，首次开启 OCR 时联网安装 RapidOCR 并下载模型 |
| DOCX 指定页 | 需要本机安装且能启动 Microsoft Word |
| AZW3、MOBI | 安装 [Calibre](https://calibre-ebook.com/download_windows) |

EXE 未签名。可在下载目录打开 PowerShell，运行下列命令，将结果与同一版本的 `SHA256SUMS.txt` 比对：

```powershell
Get-FileHash .\RapidTranslate-v1.3.3-windows.exe -Algorithm SHA256
```

1. 打开文件，选择页码或章节。留空表示整本；第一次建议只试译 1–2 页。
2. 选择字体和[提示词模板](#提示词模板)，按需填写术语表。密排报纸建议先将并发上限设为 4–6 路。
3. 点击「开始翻译」。图形界面在原文旁生成 `书名_zh.扩展名`，不会覆盖原书。命令行默认写到当前目录，可用 `-o` 指定输出目录。
4. 查看日志并校对数字、专名和分栏顺序。个别失败段落可能保留英文。中断后若有进度文件，可点击「继续翻译」。

## 报纸翻译

选「杂志类」，先在 PDF 阅读器中尝试选中正文，再根据文件类型设置：

| PDF 类型 | 段落优化 | OCR 识别文字 |
| --- | --- | --- |
| 正文可选中的多栏报纸 | 开 | 关 |
| 纯扫描报纸或文字页与扫描页混排 | 开 | 开 |
| 有文字层的普通单栏书籍，使用 BabelDOC 排版 | 关 | 关 |

例如，要试译一份扫描报纸的前两页，填写 `1-2`，勾选两项，设置并发 `6`。确认标题、图注与续文位置正确后，清空页码再翻译整份。页码按 PDF 文件顺序计算，不是印刷版号（如 A1、B2）。

- 文字版：用字形坐标去掉连字和字间的虚假空格，避免 `confi dence` 等断词。扫描版：整页 200 DPI，低置信度短行和疑似误读的转版页码局部以 300 DPI 复识，每页最多 24 处。整页检测候选上限提高至 4096，避免密集天气表占满默认的 1000 个候选框后漏掉页首正文。并发路数控制翻译接口，不会同时加载多套 OCR 模型。
- 用栏间空隙、缩进、标题、署名、图注、`SEE … ON A8` 等转版提示分段。同页跨栏续句会先合译，再按各块原文字宽分回。「杂志类」可对同一分版中有明确双向页码、唯一对应且单词被连字符截断的续文再合译。多个故事同时转到同一页时不猜测配对。
- 英文行末连字符按上下文启发式处理；例如 `Decem- / ber` → `December`，`four- / hour-long` → `four-hour-long`。专名、复合词、小字和密集表格仍需人工校对。未翻译的段落保留原始文字或图像。
- 《纽约时报》等密排报纸：区分并排标题、双行署名、栏目小标题和栏内摘引，尝试将评论版首字下沉的大写字母接回首词；统一转版提示（如 `From Page A1` → `上接A1版`）。局部重读可补回被漏掉的短词，倒排问答通过高置信度反向复识后按原方向排回。「杂志类」会尽量保留照片内的短标识、密集车架号等编码区域、地图上的密集州名缩写、气温表和气温色带附近的短标注，减少遮挡与误译。广告、填字格、天气图和行情小字不保证识别正确。

## AI 复核

**仅限 PDF，默认关闭。** 用「段落优化」或 OCR 翻译 PDF 时，可在每页初译完成、排版前请第二个模型复核。混合 PDF 建议两项都开；只开 OCR 时，交由 BabelDOC 处理的文字页不复核。不支持直接对已经生成的中文 PDF 做双语核查。

1. 在 [OpenRouter](https://openrouter.ai/settings/keys) 注册并创建 API Key。打开 PDF，勾选「段落优化」及需要的 OCR，点「AI 复核：关」。
2. 输入密钥，或留空读取环境变量 `OPENROUTER_API_KEY`。程序自动通过 [OpenRouter 账户模型接口](https://openrouter.ai/docs/api/api-reference/models/list-models-filtered-by-user-provider-preferences-privacy-settings-and-guardrails) 获取模型，不提交文档。仅列出当前账号目录中标记 `:free`、输入输出及请求价格为零、支持文本输入输出的具体模型，排除随机路由及 `~` 动态别名。点击「刷新」可重新获取。401/403 请检查密钥状态和权限。
3. 从下拉框手选复核模型，确认下方模型 ID，设置每页复核段数（默认 3，范围 1–5），点「同意并启用」。主翻译模型不变。复核只请求指定模型，失败保留原译，不换模型、不转付费。重新选文件后需重新启用；继续翻译沿用界面当前复核设置，重跑可能再次占用额度。

**命令行**：先在本地配置 `OPENROUTER_API_KEY`，用第一条命令查可用模型，然后把第二条中的占位符换成第一列的完整 ID。`--ai-review` 必须配合 `--review-model` 使用。

```powershell
python book_translate.py --list-review-models
python book_translate.py paper.pdf --template magazine --layout --ocr --ai-review --review-model '模型完整ID' --review-limit 3
```

### 哪些修改会被采纳？

本地先筛选疑似漏译、否定遗漏、译文重复、长短异常、数字不符和需要大幅缩小字号的段落。跳过部分网址、照片标记、转版提示、待匹配的转版断词等。按页序处理，页内优先提交疑点多的段落，每段一次。**上限按页计算**，每页最多提交设定段数，超出的疑点仍记录到 JSON。只允许高置信的修正，且要通过数字、部分缩写标识、改动幅度、排版容纳度和疑点减少等检查。遇到超时、限流、回应无效或无法安全修改时保留原译。它不能核实报道事实，不能保证译名正确，也不会重排栏位或看原图辨认 OCR 错字。

### 如何查看修改？

输出 PDF 旁的 `书名_zh.AI复核.json` 记录指定模型 ID `model`、原始页码 `original_page`、输出页码 `page`、段落序号、疑点、原文 `source`、原译 `before`、处理状态 `status` 和已采纳修正 `after`。未提交的候选也在记录中。记录含文档内容，请妥善保管。

**排查问题**：模型列表为空时检查账户是否允许使用免费文本模型。HTTP 401/403 时检查密钥与权限，更新后点「刷新」。HTTP 429 表示限流，本次停止继续提交，保留未复核的初译。请勿在问题报告或截图中公开密钥。

**隐私：** 开启后会将选中的原文、初译和疑点类型发给 `https://openrouter.ai/api/v1/chat/completions` 及其路由到的提供商，不发送整个 PDF、图片、路径或手工翻译要求。请查阅[提供商的数据保留政策](https://openrouter.ai/docs/guides/privacy/provider-logging)。程序不把密钥写入进度、日志或复核记录。敏感内容不要启用。

## 隐私与使用边界

**待翻译文字会发送至 `https://index-translate.bilibili.com/v1/chat/completions`。**
不要提交机密、敏感个人信息或无权处理的文档。主翻译接口无需填写 API Key，
但接口可用性、限流与使用条款由服务提供方决定，本项目不保证长期可用。
进度 JSONL 可能包含原文、译文和手工要求，请按文档的保密级别保管。不支持 DRM 移除。

## 格式与排版

| 格式 | 处理方式 | 部分翻译 |
| --- | --- | --- |
| PDF | 默认由 BabelDOC 0.7.1 排版；段落优化和 OCR 模式按原页坐标回填译文 | 按 PDF 的物理页序提取所选页面，输出仅含选中页 |
| DOCX | lxml 回写原 OOXML 文字节点 | 通过本机 Microsoft Word 计算原文真实分页，再提取所选页内容 |
| EPUB | lxml 回写原 ZIP 内的 XHTML / SVG / NCX 文字 | EPUB3 导航 / NCX 目录树，支持同一 HTML 内的章节锚点 |
| AZW3 | Calibre Edit Book 容器，回写原内容后保存 AZW3 | 原书目录树选择 |
| MOBI | Calibre 原生 MOBI 读取与写入，保留 old / both / new 子类型 | 原书目录树选择，包括 MOBI6 二进制目录 |

保留的是文档结构、样式和排版设置：DOCX 的段落、字符样式、粗斜体、表格、页眉页脚、图片和关系；电子书的 CSS、标签、图片、字体、封面与链接资源。EPUB / DOCX 中未修改的资源内容按字节复制。AZW3 / MOBI 保存时会重建二进制容器；MOBI6 本身的样式能力有限，不能保证复杂样式与所有阅读器中的原显示完全一致。

**译文长度和中文字体会影响自动换行、表格高度和分页，因此不能承诺逐页逐像素不变。** 电子书本身还会随阅读器、字号和屏幕尺寸重排。

## 译文字体

界面和命令行默认使用宋体，可选择宋体、楷体、仿宋、黑体、微软雅黑。仅为译文和识别出的代码设置字体，保留原有字号、段落、表格、图片及其他排版设置。

- DOCX / EPUB / AZW3 / MOBI：正文使用所选字体；代码使用 Consolas，中文注释使用宋体，电子书还提供 Courier New / monospace 等回退字体。字体文件不嵌入这些格式，阅读器需安装相应字体；阅读器设置及 MOBI6 的格式限制可能影响最终字体。
- PDF：从本机 Windows 字体目录读取实际字体，用于测量、排版并嵌入输出。所选字体缺失时会在翻译前提示。粗体优先使用微软雅黑粗体，斜体优先使用楷体，以保留强调层次。
- PDF 中识别出的代码保留原等宽字形、位置和缩进；中文注释使用宋体。

## 页码与章节规则

- 页码从 1 开始，表示文件中的物理页序，不是正文印刷页码或罗马数字页码。接受 `1-3,5,8-10`，自动去重并按原文顺序输出；倒序、0、越界和无效输入会报错。
- DOCX 整本翻译不需要 Word；**DOCX 按页翻译需要 Windows 上能正常启动的 Microsoft Word**。页边界以本机 Word、已安装字体和排版设置为准，提取后译文可重新分页。复杂跨页表格和分节内容建议核对输出。
- 电子书选择目录项后，输出阅读顺序与目录只包含所选内容。为保留链接与图片等依赖，包内可能保留未选中的资源文件；这些内容不提交翻译，也不进入正常阅读顺序。此功能不等同于敏感信息彻底移除工具。
- 没有导航目录时，尝试从正文标题生成目录；只有正文文件时按其阅读顺序提供选择。原书为扁平目录时不会凭空生成层级。
- 关闭目录窗口会保留当前选择；首次打开的默认范围为整本。

## 提示词模板

| 选项 | 翻译要求 |
| --- | --- |
| 科技类 | 信、达、雅；准确保留事实、公式、数值与单位；使用可靠中文术语，无准确中文解释的术语保留原文 |
| 小说类 | 忠实情节与语气，语言流畅优美；人名、地名、称谓保持一致；建议手工提供人物与术语表 |
| 教程类 | 平实易懂；程序代码、字符串、变量、路径保持原样，仅翻译自然语言注释，保留注释符号、缩进与换行 |
| 杂志类 | 根据文章内容与发表时的时事背景翻译，语言平实流畅、信达雅；保留原格式与层级，不擅自补充或更新事实 |

手工要求与模板一起传给接口，明确声明手工要求优先。可填写术语对照，如 `Mira Stone 统一译为“米拉·斯通”，Silver Bay 统一译为“银湾”`。模型仍可能出现译名或语义错误，长篇小说建议提供人物表并校对。

杂志类模板要求结合文章发表时的背景理解内容，不会联网检索新闻，也不会把原文事实更新为当前信息。

代码保护使用词法分析器识别注释。EPUB / Kindle 识别代码标签、语言提示和常见 CSS 等宽字体；DOCX 识别代码样式和常见等宽字体；PDF 对可识别的等宽代码区域保留原字形与坐标，只替换注释。图片中的代码、未标注且无法识别的代码、特殊语言或异常排版不能保证自动识别。无模板时，已识别的代码块整体保留。

## 异常处理与断点续译

- 扫描页识别完成后立即保存该页识别文本和坐标。多页任务可在下一页识别期间并行翻译已识别的页面。继续翻译会核对原文件内容、选页范围和 OCR 版本，匹配时跳过已完成的识别。进度文件含原文和译文，请妥善保管；从头开始会一并丢弃 OCR 进度。
- 每译完一段或一个长段片段立即写入进度文件 `<原文件名含扩展名>.翻译进度.jsonl`（与输出同目录），可恢复已经成功写入的译文。
- 批次结构异常或超时时自动二分重试并保存成功的子批次；接口正常但个别段落始终失败时，跳过该段并保留原文，继续往下翻译。
- 接口整体不可用时，依次等待 30、60、120 秒重试；仍不可用则停止请求。若已有成功译文，把已译内容排版输出为 `<书名>_zh_未完成.<后缀>`（未译部分保留原文）。
- 排除故障后，在界面点击「继续翻译」，或在命令行再次运行同一命令，会沿用上次的设置，只补译缺少的段落。命令行加 `--restart` 可丢弃进度从头翻译。
- 开启「段落优化」的 PDF 即使仅个别片段失败，也会输出 `_未完成.pdf` 并保留进度，命令行返回 2。成功补译后自动清除进度。从 v1.1 升级后，OCR 脚本和分段规则已变，旧进度中的扫描页需重新识别，切分方式变化的段落需重新翻译。其他模式在没有整体中断时会清除进度，即使个别段落被跳过。断点续译适用于「段落优化」/ OCR 的 PDF 以及 EPUB、DOCX、AZW3、MOBI；未勾选这两项的 PDF 由 BabelDOC 翻译，不支持续译。

## 接口并发

- 翻译并发上限默认 32 路，可在界面「接口并发上限」或命令行 `--workers` 调整，范围 1-64；填 1 即逐批串行。
- 同一段文字只会由一路翻译：各路先登记自己要译的段落，重复出现的段落等先登记的一路译完后直接取用。
- PDF 段落翻译从最多 6 路开始，按响应动态调整，不超过设置值。HTTP 504 时暂停 1 秒，同一波超时只减半一次；整批超时先缩小批次，单片段连续 504 最多尝试两次。480 字符是客户端正文预算，不含提示词和 XML，不是接口官方限制。服务繁忙也会超时，频繁发生时先降到 2–4 路。
- 收到 429 / 502 / 503 时一起暂缓，参考 Retry-After（最多 300 秒），恢复后逐步提速。小说模板依赖前文译名，按批串行。
- 异常处理与串行时相同：失败的批次二分重试，个别段落跳过并保留原文；接口整体不可用时只由一路探测和等待，其余各路停下，随后保存进度并输出已译内容。
- 勾选 OCR 时，原文字层去掉首尾空白后不足 50 个字符的页面按扫描页处理。只开段落优化不会对图片做 OCR。两项都不开时使用 BabelDOC，不使用上述 PDF 段落分批策略。
- 逐页流水线日志里的批次和预计剩余时间是**当前页**的，不是整本。只开段落优化、不启用 OCR 或复核时，非小说模板可跨页并发，按整个任务统计。`OCR 识别完成` 只指识别阶段；`正在排版` 不会重译整页。接口请求数含重试和健康探测，不含 AI 复核、代码注释和 BabelDOC。缓存命中时某页可为 0 次请求。

## 从源码启动

建议 Windows + Python 3.12：

```powershell
git clone https://github.com/SaulZane/RapidTranslate.git
cd RapidTranslate
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python gui.py
```

```powershell
python book_translate.py book.pdf -o output --layout --workers 6
python book_translate.py scan.pdf -o output --ocr --pages '1-5'
python book_translate.py book.epub -o output --workers 16
```

## 外部工具与依赖

PDF 使用 BabelDoc 0.7.1。程序优先使用 `tools/BabelDoc-fonts` 独立环境；缺失或版本不兼容时，会通过已安装的 uv 配置该环境。已适配新版原生排版流程：先嵌入所选 Windows 字体，再由 BabelDoc 使用相同字形测量、排版并输出，同时保留 PDF 标准字体的粗斜体。可手工配置：

```powershell
uv venv --python 3.12 tools/BabelDoc-fonts
uv pip install --python tools/BabelDoc-fonts/Scripts/python.exe 'BabelDOC==0.7.1'
```

AZW3 / MOBI 需要 Calibre。程序会查找 PATH、默认安装位置和程序相邻或上一级的 `tools/Calibre Portable/Calibre/calibre-debug.exe`。也可指定：

```powershell
$env:CALIBRE_DEBUG = 'C:\Program Files\Calibre2\calibre-debug.exe'
```

OCR 使用 RapidOCR 3.10.0（PP-OCRv6 中型检测 + 英文识别模型，onnxruntime CPU），安装在 BabelDoc 环境中；首次勾选 OCR 时自动安装并下载模型（需联网）。可手工安装：

```powershell
uv pip install --python tools/BabelDoc-fonts/Scripts/python.exe 'rapidocr==3.10.0'
```

识别以 200 DPI 进行，四核 CPU 上密排报纸约 45–100 秒/页、杂志约 10–40 秒/页；页码范围只识别所选页面。表格按单元格文字识别，表格线和公式保留为原图。

不支持受 DRM 保护或无法解析的加密文件；不进行 DRM 移除。未勾选 OCR 时，图片文字、嵌入对象和书籍元数据不做 OCR 或翻译。XML 损坏时停止，不通过自动修复改变原结构。

## 命令行

```powershell
python book_translate.py book.pdf -o output --pages '6-8,9,11' --template science
python book_translate.py book.docx -o output --pages '1,3-5' --template tutorial
python book_translate.py book.epub --list-chapters
python book_translate.py book.epub -o output --chapters '1.2,3' --template fiction -r '人名与地名采用指定译名'
python book_translate.py book.mobi --list-chapters
python book_translate.py book.mobi -o output --chapters '2,5' --template tutorial
python book_translate.py book.azw3 -o output --template science
python book_translate.py scan.pdf -o output --ocr --template magazine
python book_translate.py newspaper.pdf -o output --layout --ocr --template magazine --pages 1-2 --workers 4
python book_translate.py magazine.epub -o output --template magazine --font kai
```

章节编号以该文件的 `--list-chapters` 为准；父编号包含其后代。`--pages` 仅支持 PDF / DOCX，`--chapters` 仅支持电子书，`--ocr` 仅支持 PDF。原 `pdf_translate.py` 入口仍兼容，支持全部五种格式。

`--font` 可选 `song`（宋体，默认）、`kai`（楷体）、`fangsong`（仿宋）、`hei`（黑体）、`yahei`（微软雅黑）；代码字体单独保持等宽。

## 测试与构建

```powershell
python -m pip install -r requirements-dev.txt
python scripts/create_samples.py
python -m pytest -q
python -m PyInstaller --noconfirm IndexTranslate-Books.spec
```

`tests/` 使用模拟接口和合成文档，部分集成测试需要 Calibre / Word / BabelDOC / RapidOCR。
`tests/test_pdf_pipeline.py` 覆盖 48 页并行流水线、每页复核额度、长段预拆、混合 PDF 分流、缓存续译和 504 降并发。
`tests/test_newspaper.py` 和 `tests/test_times.py` 覆盖报刊断词、分栏、转版、局部复识、倒排答案、排版、OCR 续跑和并发回归。
`scripts/create_samples.py` 生成自编样例；smoke 脚本的 `--live` 会调用真实接口。
本地书籍、译文、样例与运行日志不随仓库公开。

构建结果为 `dist\IndexTranslate-Books.exe`，发布时改名为 `RapidTranslate-v1.3.3-windows.exe`。外部工具、OCR 模型和 Windows 字体不随 EXE 分发。组件及许可说明见 [THIRD_PARTY.md](THIRD_PARTY.md)。
