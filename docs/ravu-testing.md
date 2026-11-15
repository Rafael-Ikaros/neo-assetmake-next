# RAVU / Hermite 默认配置、部署与验证边界

## 1. 当前默认入口

分支 `feat/ravu-preflight`，基线 `f93012f`。普通和RIFE两套内置模板现在均以 **`FINAL_RESIZER = resize_final`** 默认处理最终内容几何。旧候选开关及最终Lanczos分支已移除，不需要复制脚本切换True；通过正常 executor/worker/VSPipe 使用同一路径：

- 放大（含单轴/非整数）：真实RAVU浮点后端的源码路径。
- 纯缩小：严格libplacebo Hermite，核随缩小倍率扩展。
- mixed：Hermite只降下降轴，再RAVU只升上升轴。
- 等尺寸：`resize_final` 原对象直通。模板另为成品加设备适配标记，不更改helper的identity契约；`_AssetMakerGeometryCandidate`只是沿用的内部属性名，不再代表可切换候选模式。
- 没有候选Lanczos成品模式、异常时回退，旧 `placebo` wheel也不是严格后端的替代品。`_legacy_yuv16_backend` 仅保留为明确调用的旧接口诊断参考，不在默认选择链中。

**正常GUI不是独立读取output1。** worker先调用完整 `validate_script_outputs`，读取output0首/中/尾哨兵；导出预检和固定runner走 `validate_encoding_outputs`。验证没有放松；现在脚本头还声明严格后端必需函数，因此缺包将使**整个正常加载明确失败**，即便等尺寸或下一步只想看editor。先前“缺GPU不影响正常编辑”的表述不成立。独立跳过正常验证器、只读上游output1/2的惰性事实不能作为GUI可用的证明。

审核方已在隔离入口验证共享owner包；当前源码默认切换不代表已生成或发布新EXE。必须先部署下面的必需包，源码与冻结版才会使用同一已验证后端；二进制不随Git checkout分发。

### 部署同一个已验证原生包

- 当前工程包：`.research/native-shared-bundle-01`，保留原包不覆盖；尚未提供公开下载地址，不自动下载或重建。
- DLL SHA256：`bfdc7733ca38d24a68ffe9546bdbeed6aac1ff9b6cd9fd18d799ca7b07bbd25b`。
- manifest SHA256：`c372545373fe6c7a92aa75383b9bd03ca909d626fb51bf24cd85754962ffe5f1`。
- `resources/packaging/vs-ravu.json` 是应用的必需包锁，不是可选VSRepo清单；锁定上述两个SHA。包内 `manifest.json`继续逐文件锁住10DLL及全部许可/重建源码，并列出基线CRT需求。

干净 checkout 不含原生包。运行源码或构建前，如果源码根缺少 `tools/vs-ravu`，先在源码根用下列任一方式安装。已有匹配包可跳过。

```powershell
uv run python -I native/assetmaker_placebo/install_bundle.py `
  --bundle .research/native-shared-bundle-01 --app-dir . `
  --expected-manifest-sha256 c372545373fe6c7a92aa75383b9bd03ca909d626fb51bf24cd85754962ffe5f1
```

如果持有已交付的 ZIP，可在源码根安装同一份原生包。

```powershell
uv run python -I native/assetmaker_placebo/bundle_archive.py install `
  --archive .research/assetmaker-ravu-shared-01.zip `
  --sha256 1e49e5cc4bc2904987b90b59fdcb7223838ae754fe338e860948a6fafcff2438 `
  --app-dir .
```

两种方式均只复制和校验数据，拒绝覆盖已有包。要部署到另一份源码或便携应用，可将 `--app-dir` 改为对应的根目录。运行时需可用的 Vulkan 驱动，基线 CRT 须与 R79 清单匹配。若未部署完整包，默认入口会明确报依赖缺失。

构建者先在源码根安装上述包，再运行build.py。构建会核必需锁、manifest/DLL及所有payload、基线CRT；缺包报 `native.bundle_required`，缺锁报 `native.bundle_lock`，未认可包报 `native.bundle_pin`，损坏payload报 `native.bundle_hash`，在cx_Freeze开始前停止。插件只放plugins、依赖仅入deps搜索路径；完整包和必需锁按相同相对路径收进冻结树，冻结后再次验证清单与源码一致和全部payload，失败不会进入后续安装/便携打包。没有自动下载或Lanczos回退。

正常源码与冻结入口均由RuntimeLayout识别`tools/vs-ravu`；已有但不符合必需锁的包在布局解析时拒绝。worker/VSPipe在执行两套内置模板前还共用 `verify_native_plugin_requirements`：依据应用根和实际所选脚本路径识别内置模板，强制验证完整必需包，并要求已注册的 `assetmaker_placebo.plugin_path` 恰为该包入口；不能以配置目录中的旧ABI1 DLL或未知来源代替。缺包报 `native_plugin.bundle_invalid`（包含可操作的 `native.bundle_required` 安装诊断），已加载来源不符报 `native_plugin.source_mismatch` 并提示移除旧覆盖、重启worker。连等尺寸素材/只看editor也一样。独立自定义脚本（包括外部同名副本）保持已有显式目录规则，不强制绑定内置包；原生函数仍须满足各自协议。worker/VSPipe共用依赖目录长期句柄、完整包/必需锁指纹；RIFE仍单独按需部署，缓存身份语义不改。

### GitHub Actions 在冻结前取包

公共 `.github/workflows/build-app.yml` 现在支持独立RAVU ZIP配置，不改变原R79媒体地址/SHA。Build（push/PR/手动）和Release仍调用同一公共workflow；以下仓库变量对两者均生效，无需修改调用方：

| Repository Actions variable | 值 |
| --- | --- |
| `RAVU_BUNDLE_URL` | 用户另行提供的、runner可直接读取的 **HTTPS ZIP** 地址；不是网页或本地路径 |
| `RAVU_BUNDLE_SHA256` | `1e49e5cc4bc2904987b90b59fdcb7223838ae754fe338e860948a6fafcff2438`（本次交付ZIP的真实SHA） |

位置：仓库 Settings → Secrets and variables → Actions → Variables。这里只说明配置方法，本轮**没有修改GitHub设置、上传、发布或触发workflow**。尚无公开下载地址，用户须在适合的托管位置提供下面同一ZIP；地址可配置不等于该地址已部署。

本地ZIP：`.research/assetmaker-ravu-shared-01.zip`，41个文件与 `.research/native-shared-bundle-01` 逐字节相同；ZIP根直接包含manifest.json/plugins/deps/source/licenses，不再包一层目录。可用以下命令从同一包生成新的输出文件，不覆盖旧ZIP：

```powershell
uv run python -I native/assetmaker_placebo/bundle_archive.py create `
  --bundle .research/native-shared-bundle-01 --app-dir . --output <新的ZIP路径>
```

ZIP SHA与内层manifest SHA `c3725453...ffe5f1`、DLL SHA `bfdc7733...bbd25b`是三个不同值，不得混填。重新压缩可能改变ZIP SHA，必须填写实际ZIP的SHA，但内层manifest/DLL及全部payload仍须匹配既有 `resources/packaging/vs-ravu.json`，不能用仓库变量放宽它。

如果另一个workflow直接调用build-app.yml，可传 `ravu_bundle_url` / `ravu_bundle_sha256` 覆盖仓库变量；现有手动Build与Release使用变量回退即可。未配置或非HTTPS/无效SHA会在早期明确报错。

执行顺序：校验配置 → 取得并校验R79（原流程不变）→ 缓存或下载RAVU ZIP → 无论缓存命中与否先核ZIP SHA → 用新的临时目录解包 → 核固定manifest/DLL和全payload/CRT → 调现有install_bundle安装到tools/vs-ravu → Python测试/冻结。缓存键包含必需锁和ZIP SHA，缓存不能替代验证。下载内容独立目录保存，脚本以`python -I`从源码根运行，不执行归档内脚本或DLL。

build.py既有冻结前收包/冻结后验证仍生效；Actions还对冻结目录和解压后的便携目录调用 `bundle_archive.py verify-tree`，核其必需锁与源码相同及完整原生payload。此工具只作静态校验，不新增GPU探针。已有workflow渲染/应用验收仍保留，实际运行成功需相应运行时/驱动；本轮未执行Actions或实际冻结。

## 2. 三项可审核实现

### RGBS / RGB / YUV / GRAY 浮点RAVU

- Python：`assetmaker_vs/final_resize.py`、`ravu_float.py`。RIFE前置转换是RGBS/full，`cached_rife` 保存RGBS像素及帧属性，output1/2、trim/crop前时间轴和cache identity不改。
- 原生：`native/assetmaker_placebo/assetmaker_placebo.c`、`native_contract.h`、CMakeLists、SOURCES.md。独立 `assetmaker_placebo` 命名空间，Capabilities ABI1/strict_dispatch/float32_textures/raw_signal/renderer_bypass/hermite_widening必须满足。
- RGBS full直接把原值送原生RGBS，不进入UNORM16。常见imwri RGB整数转换为RGBS，RAVU后恢复原格式/位深；GRAY float直接处理，YUV仅作无目标宽高的矩阵/范围/色度转换后重建，最后恢复原格式。帧数、fps、props和最终SAR由外层检查/恢复。
- MAIN RGB变体共享亮度分类、36tap权重，逐RGB通道重建。shader派生保留权重和原始域分类阈值；仅中心16邻域的AR幂运算作每通道局部可逆映射（包含[0,1]），还原lo/hi再对原域结果clamp。不做全帧min/max归一化，不让远处离群值改变局部分类。不做DC系数归一化。
- P3-D65/H.273 `_Primaries=12` 使用由Display-P3 xy+D65推导的Y系数 `(0.2289745640697488, 0.6917385218365064, 0.079286914093745)`，不冒用709。固定libplacebo7.387.0 `colorspace.c:1269–1273`、R79 `VSConstants4.h` ST432_1=12、W3C CSS Color4 §10.4 Display P3表已核对；其D65不同于DCI-P3白点。分类不改变source transfer，P3常见sRGB transfer标签保持原值。
- RGBH/其他受支持half格式在非identity入口先无损拓宽float32，**整个mixed/分场管线只在最终边界恢复half一次**；不让Hermite与RAVU中间发生half量化。逐平面Hermite及浮点适配私有接口也显式支持half拓宽。正常half舍入/极值重建后的half可表示性仍由原格式与R79转换界定；不宣称half结果有额外float32有效位深。
- 保留原版LUT `rgba16f`：libplacebo的Vulkan emulated格式是float32 host/fp16 GPU；与必须32F的**信号**纹理是两个契约。之前推断payload为float32就必须改rgba32f是错误的，已撤销。PSD特征值仅加max(.,0)避免舍入sqrt负值。
- 源transfer不线性化、不tone-map、不隐式改变色域。当前明确支持709、601系、2020NC矩阵和相应primaries；非709分类亮度系数是项目适配边界，尚未经对应GPU素材验收，不宣称上游HDR训练质量。有限float32且绝对值<=1e8是保守实现范围（不是认证上限），超出或非有限/不可表示结果明确失败。

### 隔行同帧分场/重织

- `SeparateFields(modify_duration=False)` → 各场独立resize → `DoubleWeave` → `SelectEvery(2,[0],modify_duration=False)`。
- 必须取DoubleWeave的偶数项，仅配对原帧2n/2n+1，不能穿插相邻原帧；两处duration开关关闭，保留VFR持续时间和timestamp；`_Field`按实际行奇偶，动态BFF/TFF由R79处理。最终SAR按**原始整帧→最终目标**统一计算。
- 场纵向中心偏移按 `_Field` 区分。420 Hermite色度 `sy=field_shift+progressive_chroma_shift/2`，不是除错field_shift；六siting的Y/U/V非平场渐变已与R79 zimg对照。
- 源/目标每个场平面必须有偶数行：420 luma高4对齐；垂直subsampling>1明确不支持。奇偶高度错误不静默裁掉一行。
- 上游旋转：隔行源90/180/270当前候选保护明确拒绝，避免Flip/Transpose之后场标记失真；这是模板上游边界，不是helper所有旋转都已经支持。
- 裁剪保护只在**output0真正调用CropAbs前**，依据crop_safely最终限幅/对齐参数。尺寸不足而直通的无效裁剪不误拒绝；editor/output1和RIFE共享output2不附加裁剪保护。无纵向色度抽样的RGB/444/422允许奇数top，R79自动翻转场序；420 top%4!=0或场高不合法明确拒绝。
- RIFE仍未支持隔行插帧；候选guard即使cache命中也验证实际源端点。固定 `r9_mod_v33/RIFE/plugin.cpp:79–85,95`：只在有余数且 `n < output_count-floor(target/source)` 时请求第二端，尾部只复用src0，不能无条件ceil。四帧24→41的n5只读源2，不误读源3；n4真正依赖源3时仍拒绝隔行。

### HOOK失败/跳过明确报错

严格原生不经过renderer，直接用公开pl_hook协议和明确FLOAT32目标。每帧reset dispatch及hook；要求非failed、返回TEX、恰好一个本帧get_tex拥有的目标、格式/尺寸匹配。WHEN=false、缺BIND返回NONE、GLSL/parser/分配/upload/dispatch/download失败一律VS创建/帧错误，完整成功前不交帧，没有辅助滤镜代替RAVU的成功分支。

若未来使用renderer，仍须检查 `pl_renderer_get_errors().errors & PL_RENDER_ERR_HOOKS`，因失败hook可被禁用后渲染继续。当前源码绕开该吞错通道，不拿“日志说Executing”“阶段属性”“render返回true”当执行证据。

**以上源码和接口/CPU参考验证本身不是GPU执行证明。** 审核方的共享owner真实运行证据另见第6节；全面故障注入、各驱动和所有格式/transfer/素材组合仍未验收。

## 3. 设备编码边界：脚本SAR/场序 ≠ MP4信令

R79 VSPipe Y4M header固定 `Ip A0:0`，现有x264命令不传场序/SAR。因此helper保持隔行与DAR不能证明最终MP4也保持。

用户已确认的设备方案B是：**原帧率实际去隔行、方形像素、按DAR留边**，不再沿用早期编码拒绝方案。候选模板给output0标 `_AssetMakerGeometryCandidate=1`，`device_adaptation.py`只在编码边界逐帧执行，脚本/普通预览输出的场序和SAR不改：

1. 隔行帧用R79 `resize.Bob`空间重建，再 `SelectEvery(2,[0])` 取每原帧的时间首场。BFF/TFF由每帧标签实际决定，非倍帧、不跨相邻原帧；承认放弃另一场的独立时刻信息/部分纵向细节，不宣称运动自适应或完整双场运动重建。只有真实Bob处理后才标逐行；逐行帧分支绕过Bob，因此可混合逐行/隔行。两入口输出N/nominal fps不变，编码面保留原逐帧duration/timestamp/marker。
2. 用当前script output0的SAR算DAR，将图像缩入display画布，空余部分加黑边；原始1:1的362→360舍入和原始4:3都走同一规则。例360×640、SAR4:3→有效360×480、上下各80；181:180→360×636、上下各2。YUV420有效区和边偏移按偶数网格，DAR仅存在不可避免的整数网格舍入误差；极端比率不足2像素明确拒绝，不能强夹为2像素谎称精确保DAR。
3. 编码面最终SAR1:1；black按目标range明确为limited `[16,128,128]` 或full `[0,128,128]`。display留边后再按既有顺序补coded边、安装180度旋转。coded隐藏边不等于物理display区域；硬件实际播放仍需验收。
4. 原始script SAR/DAR信息没有删除或修改。设备面因真实空间/SAR适配而可合法设SAR1、progressive。无候选标记的旧图仍返回原编码像素路径；正常逐行方形无边的候选与旧路径逐字节一致。
5. 实际MP4试验发现仅FrameProps设SAR1仍会被Y4M A0:0丢掉：首轮解码SAR0:1。`build_x264_command`因此显式传 `--sar 1:1`，将既有固定设备画布的方形像素默认变为明确H.264/MP4信令，不改变像素/帧率/CRF/preset或启用原生场编码。之后实际MP4解码SAR1:1、progressive正确。

VS编码面的VFR属性保持已验证；现有Y4M/x264/muxer仍按冻结RationalFPS产生CFR容器，不能据此宣称最终MP4保存任意VFR逐帧时长。本轮实际MP4样例是CFR。source/encoding格式转换Lanczos没有目标宽高；设备DAR fit用R79 Hermite B=C=0，仅缩小，属于已明确的设备适配而不是RAVU失败回退。视口采样、RIFE前置颜色转换保留。

## 4. 正常依赖加载、输出和打包

- 在已有VS配置 `plugins.native_plugin_dirs` 显式加入已构建严格原生包目录；worker/VSPipe共用native来源校验、Windows DLL目录句柄和runtime fingerprint。不在模板私自LoadPlugin，不改父GUI的VS加载策略。
- `build.py` 支持文件检查包含 `final_resize.py`、`ravu_float.py`、两份原始shader、来源清单和完整许可证；runtime fingerprint包含helper代码、两份LUT原件和配置插件DLL/依赖。
- 输出0为处理成品，输出1为旋转/补帧后trim/crop前编辑面，RIFE输出2仍共享缓存节点。候选最终缩放不改变RIFE cache key；新增guard不是另一套推理图。
- 已有共享owner DLL及完整闭包的固定SHA，并纳入基础构建必需验证；工作树没有自动安装该包，源码变更不等于已部署二进制或已生成冻结版。冻结版尚未实际构建，完整发行许可仍待审计；CMake重建源码见 `native/assetmaker_placebo/SOURCES.md`。

## 5. 默认切换的最小验证

本次77项定向单元测试通过，覆盖必需包缺失/错锁/损坏拒绝、冻结前收包与冻结后完整性、两套默认模板、RIFE时间轴、边界与浮点适配。使用真实已验收包在不含可启动VS入口的临时fixture内做数据安装，收集41个包文件，源码/模拟冻结树manifest/DLL一致；日常源码根缺包时准确报 `native.bundle_required`。这些是静态/单元证据，没有加载DLL、真正cx_Freeze冻结或运行GPU。本次未重跑严格/生命周期/全量探针。

复审补充：发现缺包时显式配置的旧ABI1可满足requirement，现已在worker/VSPipe共用点收口内置模板的完整包与实际来源校验。只运行 `tests.test_builtin_native_source` 和原 `NativePluginPolicyTests`，21项通过；覆盖两模板缺包/旧覆盖/未知来源/损坏拒绝、正确入口接受、自定义同名脚本保留规则和两入口参数传递。未运行DLL、严格/生命周期或真实入口探针。

### 默认切换前的历史验证记录

下列91项及无DLL正常入口报告保留原结果，包含当时False/True开关、等尺寸缺后端可用等历史条件；它们不是当前脚本头依赖行为。当前两套内置模板无开关，缺包在requirement阶段就失败，连等尺寸也一样；自定义独立调用resize_final的等尺寸原对象直通契约不变。

**当时91项定向unittest通过**，不跑全量：

```text
tests.test_media_pipeline
tests.test_candidate_boundaries
tests.test_ravu_float
tests.test_final_resize
tests.test_ravu_probe
tests.test_default_pipeline_rife
tests.test_default_vpy_pipeline.DefaultPipelineHeaderTests
tests.test_default_vpy_pipeline.DefaultPipelineSemanticTests
tests.test_vs_worker_process.VSRuntimeFingerprintTests
tests.test_media_packaging.MediaPackagingTests.test_worker_support_manifest_requires_every_runtime_helper_file
tests.test_media_packaging.MediaPackagingTests.test_missing_worker_helper_aborts_collection
```

这些历史探针使用已有 `.venv/Scripts/python.exe` Python3.12.6，`-I -B`且隔离副本显式置sys.path首位。CPU NumPy参考只在测试中解码锁定权重，不执行上游shader/生成器；覆盖原[0,1]方程对照、signed/over-one、远场离群点隔离及sub-half输入差异。NumPy不进入VSPipe运行依赖。

### 真worker / 真固定runner（无候选DLL）

新增 `tests/helpers/probe_candidate_entries.py`：已有可信R79仅复制进隔离副本 `tools/media/runtime`（77文件约140MB，未改主线）。以真实SyncVSWorkerProcess启动/正常加载/request editor，并另跑worker `for_export=True`、固定assetmaker_runner.vpy + 真VSPipe + runtime/job fingerprint。

`.research/normal-entries-03/result.json` 的10组均通过预期；兼容扩展 `.research/normal-entries-compat-01/result.json` 共14组（含P3/RGBH）均符合预期：

- baseline正常加载；候选缺strict插件时**正常GUI拒绝**且runner同报ravu.plugin_missing；候选等尺寸无依赖可加载。
- 新设备B政策的最新正常入口证据为 `.research/device-normal-entries-01/result.json`：隔行、原始非方形SAR、原square舍入均成功预检和runner。所有成功组额外实际输出原始YUV帧，worker for_export编码面与固定runner的Y/U/V SHA逐一相同，不只是--info通过。
- 原square 362→360和原4:3缩放case在script最终几何处使用明确Hermite测试替身；设备去隔行/SAR fit/留边则是真实R79。替身不计GPU算法证明。早期normal-entries-03/compat-01中的编码拒绝记录是历史政策，不再代表当前行为。
- **实际default模板**复制后False默认、True缺依赖、True等尺寸三组，真实imwri读PNG，通过正常worker/runner。RIFE模板的候选分支有语义/guard回归，但本轮未运行真实RIFE DLC/GPU。

### 实际设备像素与最终MP4（无候选DLL）

- `probe_device_adaptation.py`：`.research/device-adaptation-{uv,embedded}-02/result.json`。limited/full × 安装0/180四组，16个乱序帧含progressive/TFF/BFF混合、逐帧SAR变化；所有平面有效区像素匹配时间首场，范围黑边、coded补边和安装方向正确；N/fps/VFR属性/marker保持，原始script帧标签与SAR未改。正常逐行方形无边像素与旧编码路径完全一致。
- `probe_device_mp4.py`：真正正常worker导出预检后，用项目MediaEncoder执行固定VSPipe runner→已有x264→已有MP4Box，再由已有R79/lsmas解码实际MP4。`.research/device-mp4-04/result.json`：自包含合成job，无需先前scratch fixture；4帧、30000/1001、progressive、SAR1:1、TFF/BFF首场Y80/160交替和limited黑边16均通过。实际视频SHA-256 `8720da3e05759c1e10f116061ada58b3f8ca9292c16034cde17fa658c6984f8a`，这是视频而不是插件哈希。未做物理设备播放。
- 该实验初次有测试脚本多传preset参数的TypeError（已修）；第二次实际MP4像素正确但SAR0:1断言失败，促成显式x264 SAR信令修正，第三次才全部通过。没有掩盖失败或把前两次计为通过。

### P3-D65 / RGBH兼容回归（无候选DLL）

`tests/helpers/probe_p3_half.py` 在实际R79上，用锁定真实RAVU权重的CPU数值参考实现严格原生接口，Hermite用明确zimg替身。`.research/p3-half-reference-02/result.json` 20组覆盖P3 RGBS、P3 RGBH、709 RGBH、P3 RGBH TFF/BFF各四种非整数几何（28×20、12×8、12×20、28×8），另检查16×12 identity原对象。验证half拓宽像素完全相等、两阶段只32bit、输出原格式/primaries12/transfer/range、signed-over-one、fps/帧数/marker/最终SAR。另有全部有限IEEE half拓宽/恢复的穷举证明与P3系数独立矩阵推导单测。

正常worker/runner P3/RGBH identity可加载编辑与预检；需缩放且缺strict包时得到 `ravu.plugin_missing`，不再是旧候选 `ravu.colour`/`ravu.precision`。这是接口与CPU参考证明，不是已运行GPU或已补齐安装包。其他未列出的primaries/format仍可能明确拒绝，不能称覆盖R79全部格式。

标准：<https://www.w3.org/TR/css-color-4/#predefined-display-p3>（§10.4：R .680/.320、G .265/.690、B .150/.060、D65，Display P3 transfer同sRGB；本代码仍以帧原transfer标签为准）。

### 真R79边界与场回归（无候选DLL）

- `probe_candidate_boundaries.py`：uv与embedded Python3.12.10结果分别 `.research/candidate-boundaries-uv-01/result.json` / `...-embedded-01/result.json`。两模板真实crop函数：tiny裁剪直通、实际420错相位只拒绝output0、RGB/444/422 top1后TFF→BFF；RIFE24→41尾n5不读源3，n4拒绝前不读取结果；另测多个比率全部端点。
- `run_ravu_probe.py` 无--dll：`.research/review-full-{uv,embedded}-01/result.json`。54组TFF/BFF/动态场序、YUV444/420/RGBS、乱序请求、VFR、两种mixed；六420 siting渐变Y/U/V与zimg Hermite逐像素相同。真实R79执行，但GPU处使用明确标记的自写zimg替身。
- checker/flat/ramp、10bit相位、signed/over-one及source→final SAR均有实际R79替身检查。报告 `gpu_checks_status=not_run`，绝不把代码覆盖清单当已运行。

### 原生静态检查

Clang、C17、固定R79/libplacebo真实头：共享owner修订 `.research/native-shared-syntax-03/result.json` 对assetmaker_placebo.c和shared_gpu.c返回0且无告警。旧 `.research/native-review-syntax-01/result.json` 不覆盖共享owner。语法用已有Vulkan1.3.296头足以检查适配器；**真实libplacebo7.387 SDK构建要求Vulkan1.4头和匹配registry**，以及 `-Dvulkan=enabled -Dvk-proc-addr=enabled` / loader导入库和SPIR-V编译依赖，详见原生SOURCES。未链接/执行DLL。编辑器裸include路径报找不到SDK不等于这次语法检查失败。

## 6. 审核方严格MAIN与真实入口证据

审核方Ikaros已在其授权隔离入口按顺序完成一次完整严格探针及真实预览/RIFE/MP4。本实施会话只读取结果，没有代跑或重跑：

- `.research/retest-ravu-62ZDCQ/strict-shared-01/result.json`：`gpu_checks_status=completed`，DLL SHA与上文一致，MAIN运输、四负例、五类RAVU/mixed以及Hermite检查完成。报告中的 `default_switch_accepted=false` 是探针生成时的历史状态，不更改原始报告来伪造默认验收。
- `.research/retest-ravu-62ZDCQ/result-retry.json`：default-up、default-down、rife-up三例均`stage=passed`，正常worker与VSPipe的YUV摘要一致，含MP4回读记录。复测细节以原报告为准，不据此外推全部驱动/素材/冻结版验收。

以下保留探针准备说明及权限边界，不是要求本次重复执行。

旧 `run_ravu_probe.py --dll` 的Lypheo/LUMA实验已**显式停用**，不会再加载旧wheel SHA后调用不匹配的新后端。旧LUMA对比工具只作纯替身/字节测试，不是strict执行入口。

新入口 `tests/helpers/probe_strict_native.py` 明确要求 `--strict-dll` 和**实际本地构建SHA**，不捏造尚不存在产物的hash：

```powershell
# 仅在人类解决当前会话执行权限后才能运行；本轮未运行。
& <允许的Python3.12绝对路径> -I -B <隔离副本>/tests/helpers/probe_strict_native.py `
  --app-dir <包含R79的隔离应用根目录> `
  --strict-dll <已校验构建的assetmaker_placebo.dll绝对路径> `
  --dll-sha256 <该DLL实际64位十六进制SHA256> `
  --bundle-manifest-sha256 <实际manifest的SHA256> --output <隔离副本内尚不存在的新目录>
```

待执行检查：MAIN raw passthrough的负值/超1/亚half精度运输；五类实际训练权重重建；WHEN=0、缺BIND、无效GLSL、非MAIN parser合同全部必须在创建或get_frame时报预期错误，不能成功返回普通滤镜像素；原生Hermite checker/Point、flat/ramp断言。严格协议下**禁用RAVU本来就应该报错**，不再要求禁用路径返回像素。luma/颜色数值、GPU驱动失败、内存分配/dispatch/readback故障注入和释放压力仍须真机验收。

读：已有R79/Python、指定strict DLL及依赖、项目helper与锁定shader。写：新output的result.json和checker参考帧；不改主线、不安装依赖。若原生进程崩溃可能无法写JSON，不能把没输出当成功。

## 7. 权限与最终未完成项

历史加载第三方DLL的委派被 `[Code from External]` 硬拒绝，没有可点的一次性授权提示；历史staging/commit被 `[Untrusted Code Integration]` 拒绝。均未重试、换工具或换会话绕过；当前交付**工作树diff+新文件，无新commit SHA**。

固定MSYS2 UCRT SDK的纯编译/链接与静态PE闭包已完成，早期缺SDK阻塞已解除；`docs/native-build-blockers.md` 仅作历史记录。DLL/manifest真实SHA以最新交付报告为准。旧候选由审核方运行完整严格探针时发生0xC0000005，另有保留第9个Resample创建崩溃、逐次释放可继续的对照；本会话没有加载候选DLL。

新共享owner实现见 `native/assetmaker_placebo/shared_gpu.c/h`：每已加载插件模块一个引用计数Vulkan/log，节点仍独立dispatch/hook/纹理/LUT；同一非递归锁覆盖创建、parser、帧GPU操作和释放。最后引用销毁设备，freeNode在锁外，共享日志不捕获VSCore/Filter。`tests/test_native_lifecycle_contract.py` 是源码契约检查，不是GPU运行证明。额外待执行 `tests/helpers/probe_native_lifecycle.py:lifecycle_checks(vs)` 在已获授权且核对hash的进程中保留24个节点、并行请求、释放重建、无效parser失败及链式释放，核对Capabilities生命周期计数；不加载DLL，也不替代完整strict_checks，须由获授权审核方调用并设置进程超时以发现死锁。

共享owner完整严格探针和真实预览/RIFE/MP4的审核方证据见第6节；本次默认切换的源码、单元与真实包静态收集证据见第5节。尚未完成：全面故障注入/生命周期压力、模型质量及各色域transfer素材、物理设备播放及任意VFR容器、代表性连续帧性能、真正冻结构建和完整发行许可审计。两套模板现在默认RAVU/Hermite，但没有提交、推送、发布或版本调整；不能把源码默认切换表述为已发布新包或所有生产场景都已验收。
