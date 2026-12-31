# 严格 FLOAT32 原生后端

这是受项目管理的原生源和构建入口。已有明确授权的MSYS2固定SDK编译/链接产物及运行包；审核方在其隔离入口完成一次完整严格探针和真实预览/RIFE/MP4，本实施会话仍只做构建/静态检查，未加载、运行或发布候选DLL。当前模板已默认使用RAVU/Hermite，部署和验证边界见主说明。许可证为 LGPL-3.0-or-later；完整 LGPL/GPL 文本随源码安装。

## 固定版本和公开契约

- **VapourSynth R79**：<https://github.com/vapoursynth/vapoursynth/tree/R79>。实际捆绑运行时提供 API4.2；R79 `include/VapourSynth4.h:28–35` 在未定义 VS_USE_API_42/VS_USE_LATEST_API 时默认编译 **API4.0**，本源码沿用4.0子集，可被R79加载。不要把“在API4.2 runtime上检查”写成“二进制声明API4.2”。使用VS API指针，不链接Python，不能据此单独证明冻结版/驱动兼容。
- **libplacebo v7.387.0**：<https://github.com/haasn/libplacebo/tree/v7.387.0>。编译只接受major7/API387。`src/version.py:8–16` 使干净tag checkout产生 `v7.387.0 (v7.387.0)`；发布归档可为 `v7.387.0`（另接受裸 `7.387.0`）。`native_contract.h` 精确白名单接受这些形式，拒绝dirty、后续提交及其他版本，不使用前缀匹配。
- RAVU原件：<https://github.com/bjin/mpv-prescalers/blob/b3f0a59d68f33b7162051ea5970a5169558f0ea2/ravu-zoom-ar-r3-rgb.hook>。MAIN单pass、共同亮度分类与RGB通道重建；SHA见 `resources/vapoursynth/shaders/ravu/upstream.json`。

### HOOK执行与明确失败

`shaders/custom.h:167–259,301–337` 定义公开hook协议。本适配器不用 renderer，而以MAIN直接调用 `hook->hook`：

- `custom_mpv.c:1269–1276,1352–1357` 可因WHEN或缺BIND跳过；`1522–1530` 检查dispatch成功；`1574–1581` 只有成功dispatch且结果更新当前阶段时返回TEX。检查 `!failed && output==TEX && tex!=NULL`，并要求只分配一个、由当前get_tex拥有、尺寸和格式完全匹配的目标。NONE/跳过/失效shader均成为VS创建或帧错误，不返回辅助滤镜图像。
- 每帧 `pl_dispatch_reset_frame`；hook也每帧reset。所有输入/输出、Hermite中间/HOOK信号纹理明确为PL_FMT_FLOAT，每分量32bit和host_bits32；找不到所需硬件格式即报错，不回退half、UNORM或SNORM。
- **权重LUT和信号纹理不同**：原始 `rgba16f` 保留不变。`src/vulkan/formats.c:42–54,115–129` 的emulated格式使用float32 host（texel_size16）/fp16 GPU；`rgba16hf` 才是half host。早期仅凭hex payload是float32推断需要rgba32f LUT是错误的，已撤销。Python不重编码payload、也不做DC系数归一化。
- 若未来使用 renderer，必须检查 `pl_renderer_get_errors().errors & PL_RENDER_ERR_HOOKS`，因为 `renderer.c:1162–1166,1231–1240` 可禁用失败hook后继续普通渲染。当前直接hook路径不经过这条renderer错误吞并逻辑，以实际dispatch返回TEX作证，不看日志/阶段属性。

### 浮点信号与AR局部扩展

RavuFloat输入为RGBS或GRAYS，**原始FLOAT32原值上传**。分类阈值0.004/0.016/0.05和36tap重建使用原域值；不做全帧min/max归一化，不转换transfer、不tone-map、不更改原色域，不让远处离群点影响局部分类。GRAY复制至RGB工作通道，只读回第一个通道。

上游AR对 `0.1+sample` / `1.1-sample` 取32/33次幂，不能直接安全处理任意signed/over-one。因此派生shader只对AR的中心16样本邻域、每通道取 `lo=min(0,min(local))`、`hi=max(1,max(local))` 并作局部仿射；在此域计算原AR比值后将AR lo/hi还原，再对原域36tap结果clamp。普通[0,1]邻域映射为恒等，保留上游AR方程；PSD特征值用max(.,0)避免浮点舍入sqrt负值。原始权重/主要分类/36tap算术不改。

原始NaN/Inf明确失败；RAVU输入绝对值>1e8以保守实现上限明确失败（这不是经实测认证的HDR上限）；非有限/不可表示输出失败。不能宣称任意有限float32极值都可重建。局部AR是项目扩展，不是“上游正式HDR模型”；709以外的601/2020亮度系数由Python显式配置，仍需对应素材/transfer/GPU验收。

Python仅在需要时做无目标宽高的RGB/YUV/GRAY、范围/色度/位深转换；RGBS full直接送原值，不进入UNORM16。RGBH等half格式只在整个管线开始精确拓宽float32，mixed/分场的中间不恢复half，最终才按原half格式舍入。P3-D65/H.273 primaries12使用对应D65 Y系数（不是709），原transfer/primaries/range不变；W3C Display P3和固定libplacebo原色表见主验证说明。恢复原格式/props和最终SAR在Python完成。

### Hermite与生命周期

严格Resample只接GRAY8/16/GRAYS，Python拆平面并显式提供色度/场相位；`pl_shader_sample_ortho2`两pass、`no_widening=false`，`sampling.c:1004–1011` 按max(src/dst,1)扩核，只处理不增长轴。mixed先Hermite下降轴后RAVU上升轴。

初始化NULL、GPU/dispatch/纹理/主机分配、parser、WHEN/BIND、upload/render/download及数值错误均返回VS错误，完整成功后才交帧。实例使用fmParallelRequests（R79文档规定arAllFramesReady单实例串行）。

旧候选由审核方运行完整严格探针时发生0xC0000005；保留节点对照在第9个Resample创建时崩溃，而逐次释放对照可继续。该证据支持调查每节点新建Vulkan设备的生命周期/存活实例问题，尚不能断言驱动的具体失效原因。

修订源码 `shared_gpu.c/h` 为每个已加载插件模块共享一个引用计数Vulkan/log owner。每节点仍独立持有dispatch、hook、信号纹理、LUT和主机缓冲区。Windows非递归SRWLOCK覆盖owner获取/释放、初始化/parser、整帧GPU操作以及节点GPU析构；VS源帧请求/取得、freeNode均不持锁。初始化部分失败保留owner引用直至统一析构；先销毁节点hook/纹理/LUT/dispatch，再递减引用，最后引用退出时finish并销毁Vulkan和log。锁外freeNode允许同步级联销毁上游节点。共享log仅写OutputDebugStringA，不捕获Filter/VSCore，也不回调VS或重入锁。

Capabilities额外提供shared_gpu和gpu_references/gpu_creations/gpu_destructions快照，供保留节点/释放重建回归核对，不替代GPU数值验证。原有完整strict_checks顺序和负例不改；审核方共享owner完整严格探针及真实入口结果见主验证说明。全面并发/故障注入与压力回收仍非本次已验收范围，源码/静态检查本身不是崩溃已消失的证据。

## 两种构建不能混为一谈

### 1. 仅本适配器的语法检查（已执行，不链接）

`check_native.py` 用实际固定R79/libplacebo头和已存在的 **Vulkan-Headers1.3.296** 即可检查适配器及shared_gpu两个C文件声明。它把已核hash的config.h.in作为数据模板替换版本/feature宏；这些宏仅表达“期望的SDK配置”，**不是已经构建出该feature的证据**。不运行上游脚本、不生成DLL、不做链接/运行验收。共享owner修订 `.research/native-shared-syntax-03/result.json` 为Clang C17，返回0且无告警；旧native-review-syntax-01不覆盖共享owner。检查脚本现会先解析传入路径，避免编译器cwd变化导致相对include失效。

编辑器若无SDK include路径会报 `VapourSynth4.h` 缺失及连锁unknown type；使用CMake生成的compile_commands或该检查命令的include路径配置语言服务，不把空include环境的诊断当实际SDK检查。

### 2. 从源码构建完整 libplacebo SDK（本次未执行；本次使用官方固定SDK包）

libplacebo7.387.0的 `src/vulkan/meson.build:8–22` 检查 **VK_VERSION_1_4** 并要求匹配的 `registry/vk.xml`。不能拿适配器语法检查用的1.3.296当作构建SDK的完整要求。使用固定libplacebo源码内锁定的Vulkan-Headers子模块及其registry（或等价且经过锁定校验的Vulkan1.4 SDK）；同时提供Vulkan loader导入库及SPIR-V编译器依赖（shaderc或glslang）。

关键Meson选项（路径是由构建者准备的真实SDK路径，以下未运行）：

```powershell
meson setup <外置build目录> <已校验libplacebo7.387.0源码> --prefix <隔离SDK安装目录> `
  -Dvulkan=enabled -Dvk-proc-addr=enabled -Dshaderc=enabled `
  -Dvulkan-registry=<与Vulkan1.4头完全匹配的registry/vk.xml>
meson compile -C <外置build目录>
meson install -C <外置build目录>
```

`context.c:574–585` 只有编入PL_HAVE_VK_PROC_ADDR才有默认vkGetInstanceProcAddr；本适配器创建时明确检查PL_HAVE_VULKAN及PL_HAVE_VK_PROC_ADDR，否则返回可辨认错误。最终SDK须验证生成config.h、实际loader导入库、runtime DLL依赖，而不只写这两个宏。

在项目目录配置/构建（不运行DLL）：

```powershell
cmake -S native/assetmaker_placebo -B .research/native-build `
  -DVAPOURSYNTH_INCLUDE_DIR=<R79源码/include> `
  -DLIBPLACEBO_INCLUDE_DIR=<已构建SDK/include> `
  -DLIBPLACEBO_LIBRARY=<已构建SDK的libplacebo导入库绝对路径> `
  -DVULKAN_INCLUDE_DIR=<匹配的Vulkan1.4/include> `
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMAKE_INSTALL_PREFIX=<隔离原生包暂存目录>
cmake --build .research/native-build --config Release
cmake --install .research/native-build --config Release
```

安装包 `source/` 自含assetmaker_placebo.c、shared_gpu.c/h、native_contract.h、CMakeLists、本文及LICENSE/COPYING.GPL3。CMake优先读取同目录许可证，否则读取仓库resources路径，因此从安装出的source目录再次配置/install不会引用不存在的../../resources。包装器已通过MSVC19.50 x64 C17与官方固定SDK纯链接；源码CMake install尚未完整发行验收，不据此称可发布包已就绪。

## 本次实际采用的官方二进制SDK路线（仅构建/链接/静态）

当前会话用户已明确授权 **MSYS2 UCRT x64 libplacebo7.387.0-1和msys-sdk-lock.json的固定依赖** 用于纯构建、链接和静态检查；并未授权候选加载/GPU执行。最初按系统默认查找SDK失败，首次链接此新选定来源也曾被分类器拒绝；取得命名来源的人类明确授权后原PowerShell路径才成功，没有改用其他工具绕过。

`msys-sdk-lock.json` 固定13个官方归档URL/SHA；`fetch_msys_sdk.py` 每个包独立目录，复用仅限核SHA的归档，每次重新解包到新空目录、不执行.INSTALL或SDK程序，再合并到新的SDK树并记录每文件size/SHA。固定SDK含API387/config、导入库、Vulkan1.4.363头与匹配registry以及相关库。下载/校验记录不是DLL执行证明。

```powershell
python -I native/assetmaker_placebo/fetch_msys_sdk.py --lock native/assetmaker_placebo/msys-sdk-lock.json `
  --cache <新/已验证归档缓存目录> --sdk <新的SDK目录>
```

随后在已有vcvars64环境用前述CMake命令，`LIBPLACEBO_INCLUDE_DIR` 指向SDK/include、`LIBPLACEBO_LIBRARY` 指向SDK/lib/libplacebo.dll.a、`VULKAN_INCLUDE_DIR` 指向同SDK/include，CMake生成NMake Makefiles并build。MSVC19.50可直接消费这个真实GNU导入库；`/utf-8`及仅上游头范围的C4068 pragma处理使最终编译无告警。没有运行包内工具/安装脚本，也没有执行生成DLL。

`pack_native.py` 核对SDK所有文件仍匹配归档派生inventory，用本机LLVM **静态** 解析PE机器、导入/导出，递归收集非系统DLL，验证每条private/base依赖的命名导入在目标导出表存在。SDK `pl_version` 的返回字面量由PE代码/数据RVA静态解析为v7.387.0，绝不调用此函数。插件仅导出VapourSynthPluginInit2；所有库必须AMD64 PE32+ DLL。

```powershell
python -I native/assetmaker_placebo/pack_native.py --plugin <build/assetmaker_placebo.dll> --sdk <已校验SDK> `
  --base-runtime <app/tools/media/runtime> --lock native/assetmaker_placebo/msys-sdk-lock.json --output <新的运行包目录>
```

运行包只有 `plugins/assetmaker_placebo.dll` 作为VS入口；9个实际私有依赖在`deps/`，不把整个SDK/bin及其exe拷进去。系统API-set/Windows DLL列为系统需求；VCRUNTIME140列为已锁定R79基线需求而非复制未知系统文件。真正文件的size/SHA、闭包和symbol检查、源包归档SHA、实际许可证文本、重建源码在manifest及source/licenses中，构建源路径不混入包的SDK来源记录。

这是私有候选staging；`release_ready=false`、`DLL_loaded=false`。MSYS SDK静态合入的第三方许可对应源码/书面offer/发行法务审计仍须发行前完成，不能把已收集许可证文本等同于完整法律发行验收。

## 安装路径与共同加载（代码/无执行验证）

`install_bundle.py --bundle <包> --app-dir <应用根> --expected-manifest-sha256 <实际包manifest SHA>` 只核hash并复制到`tools/vs-ravu`，拒绝覆盖旧包，以临时同级目录验证后原子激活；不启动任何程序。当前只在独立的**不会启动的staging app**上做数据复制验证，不把包安装进正在用于测试的源/主线app。

正常RuntimeLayout在发现`tools/vs-ravu`后先全payload/base/hash/路径/PE校验；只将`plugins/`交NativePluginPolicy加载，`deps/`只入DLL搜索目录。worker与固定runner共享同一个布局和长期持有的DLL目录句柄；包manifest和全部依赖纳入同一runtime fingerprint。build.py只收集已安装且完整校验的包，保留源/冻结相同相对路径；单元fixture中已经核对指纹一致和tamper拒绝。这些步骤不执行候选。

**启动安装了这个包的VS入口会实际加载DLL，无论是否最终需要缩放；本实施会话仍禁止这样做，需独立执行授权。** 审核方在其隔离入口的严格/正常预览/RIFE/MP4记录见主说明；冻结启动、全面驱动/数值/故障注入仍未验证。包装/安装工具需要项目或带portable helper的app资源树；安装source中的CMake原生重建自含许可证，不依赖这些Python包装工具。

## 实际运行与分发边界

当前已有实际构建产物SHA及静态候选manifest，最终清单以交付报告所指的最新包为准，早期试编译hash不是最终hash。正常部署优先使用上述tools/vs-ravu包；手动native_plugin_dirs仍是既有可选接口，但要自行一致配置插件和传递依赖，不能把旧placebo wheel当回退。

两个内置模板现在均以 `FINAL_RESIZER = resize_final` 默认启用RAVU/Hermite；旧候选开关/最终Lanczos分支已移除，绝不在失败时回退。脚本头声明assetmaker_placebo三项函数；worker/VSPipe共用校验还识别两套应用内置模板并强制验证完整包、核对实际注册plugin_path就是锁定入口，拒绝显式目录旧ABI1覆盖，独立自定义脚本的显式目录规则不变。缺依赖时整个正常加载明确失败（即使只看editor或最终等尺寸）。完整必需包安装至应用/源码根 `tools/vs-ravu`，`resources/packaging/vs-ravu.json`锁定已验收manifest/DLL，源码/冻结版共用验证；构建前和冻结后都检查，缺包不产出可分发包。正常入口与审核方GPU运行证据、安装命令见 `docs/ravu-testing.md`。

本实施会话的候选DLL执行拒绝仍有效：只做纯链接/静态检查，没有加载/运行DLL，也没有全量测试、冻结启动或发布，未重试被拒的staging/commit。审核方另行在其授权隔离入口运行了共享owner包严格探针和预览/RIFE/MP4，记录见主验证说明；这不向本会话转移执行权限，也不代表完整发行法务审计或全部设备/驱动验收。
