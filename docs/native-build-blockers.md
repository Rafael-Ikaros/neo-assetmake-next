# 原生构建历史阻塞与当前解决状态

**当前状态已更新：**初始系统SDK缺失与首次MSYS2链接审批拒绝均已有明确解决路径。用户在当前会话命名授权MSYS2 UCRT x64 libplacebo7.387.0-1及锁定依赖仅用于构建/链接/静态检查后，原PowerShell审批路径成功；没有换工具绕过。现在已有真实Windows x64候选DLL和静态递归依赖运行包/实际manifest/hash。最新产物路径/SHA以交付报告为准，见 `native/assetmaker_placebo/SOURCES.md` 的实际SDK路线。

仍未加载/运行候选DLL，GPU/发行法务/最终设备与冻结启动验收未做。下文保留初次诊断作为**历史记录**，不能再把它当作当前仍无产物。不能以语法检查或源码hash冒充二进制，但当前二进制hash确为实际构建文件重算。

## 实际命令与诊断

工作目录保持项目目录，输出仅在隔离副本 `.research/native-production-configure-01`。

在已有VS2026环境执行：

```text
call "D:\JetBrains\Microsoft Visual Studio\2026\VC\Auxiliary\Build\vcvars64.bat"
cmake -G "NMake Makefiles" \
  -S D:/Project_Folder/neo-assetmaker-dev/.codex_tmp/ravu-next/native/assetmaker_placebo \
  -B D:/Project_Folder/neo-assetmaker-dev/.codex_tmp/ravu-next/.research/native-production-configure-01 \
  -DVAPOURSYNTH_INCLUDE_DIR=D:/Project_Folder/neo-assetmaker-dev/.codex_tmp/ravu-next/.research/upstream/ravu-audit-20261114/vs79-source/source/vapoursynth-R79/include \
  -DCMAKE_BUILD_TYPE=Release
```

这是命令参数记录；上面的反斜杠用于排版，不是PowerShell续行语法。实际从PowerShell用`cmd.exe /d /c`并以`call`处理路径空格。

真实结果：

```text
[vcvarsall.bat] Environment initialized for: 'x64'
-- The C compiler identification is MSVC 19.50.35722.0
-- Detecting C compiler ABI info - done
-- Detecting C compile features - done
CMake Error at CMakeLists.txt:9 (find_path):
  Could not find LIBPLACEBO_INCLUDE_DIR using the following files:
  libplacebo/config.h
-- Configuring incomplete, errors occurred!
```

已确认compiler/toolchain可用；失败原因是没有已构建的锁定libplacebo SDK，不是没有MSVC。配置还未进入原生源链接阶段。第一次shell引号写法有误、未进入构建；改用`call`后才得到以上真实SDK缺失诊断。vcvars也打印过`vswhere.exe`未在PATH的提示，但后续x64环境和MSVC ABI检查确实成功，不把这条提示误报为编译器失败。

证据：该目录的CMakeCache.txt和CMakeFiles/CMakeConfigureLog.yaml。没有通过给生产构建塞入语法检查生成的config.h来伪造SDK。

## 初次配置时缺少的真实生产依赖（现由固定官方SDK包提供）

- libplacebo **7.387.0** 已构建SDK：生成的 `include/libplacebo/config.h`、导入库/链接库、实际运行时DLL及其依赖。当前只有锁定源码和单独语法检查头。
- 构建该SDK需要 **Vulkan1.4头和完全匹配的registry/vk.xml**（上游meson.build实际检查VK_VERSION_1_4）。本地已有1.3.296仅足够检查本适配器的API语法，不是完整生产SDK。
- 当前源码默认loader契约要求SDK启用 `-Dvulkan=enabled -Dvk-proc-addr=enabled`，需要Vulkan loader导入库；系统vulkan-1.dll存在不等于有该导入库或开发SDK。
- 需要shaderc或glslang的SPIR-V编译库及对应开发文件；现有已查目录未有可用库。
- PATH未有Meson/Ninja/pkg-config；这些是从源码生成上游SDK时的构建工具缺项。适配器本身可用已初始化的NMake/CMake/MSVC，Ninja不是它单独的硬要求。

当时已具备：MSVC14.50/Windows10 SDK、clang21、cmake、uv、R79头和发行R79。后续没有向系统安装Meson/Ninja，而是只在隔离目录获取/校验官方二进制SDK数据，再用现有MSVC/CMake/NMake链接；未执行包安装脚本或任何候选DLL。

## 依赖打包尚未完成的部分

现有运行时加载接口可让worker与VSPipe使用同一显式 `plugins.native_plugin_dirs`，并将该目录代码/二进制纳入runtime fingerprint。CMake安装规则也随包携带可重建源码与完整许可证；这些源码级入口已有，并不意味着正常安装包已含插件。

初始规划为以下清单。现1–3已有静态产物/源码与无执行测试，真实安装后启动/GPU/发行审核仍未做：

1. 对生成插件和每个非系统传递依赖做Windows x64 PE静态导入/导出检查。
2. 锁定实际文件SHA-256、上游版本/构建选项、许可证；区分driver/system loader与可分发依赖，不随意复制系统驱动DLL。
3. 生成真实bundle manifest，安装到同一个可定位目录并按既有策略配置给两入口；验证源树和冻结树一致。
4. 只允许静态检查/纯构建时不加载该包，不启动会隐式LoadPlugin的冻结worker或GPU探针。

初次诊断时没有产物SHA；后续已从实际文件生成，不需要捏造URL/manifest。本页只记录历史构建阻塞，不是当前默认配置：共享owner包已由审核方做隔离严格/预览/RIFE/MP4验证，两套模板现默认RAVU/Hermite；最新固定包、源码/冻结部署及剩余验收边界见 [ravu-testing.md](ravu-testing.md)。原静态manifest的`release_ready=false`仍保留，不能等同生产发行、完整故障注入或设备播放验收。
