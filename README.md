# 自行车车架二维转三维工作台

在 Windows 本地打开车架工程图，由 DeepSeek 读取视图和标注、选择管件与连接关系。FreeCAD 执行建模，随后重新打开导出的 STEP，对照原图检查尺寸、孔、安装侧和间隙。公开教学版提供通用程序和一张自制 DXF。每位学生可以导入自己的图并保存独立项目。

## 学生首次安装

1. 在 GitHub 仓库点 **Code → Download ZIP**，将整个压缩包解压到可写目录，例如 `C:\FrameLab`。进入能同时看到 `FrameWorkbench.exe` 和 `Setup-Workbench.cmd` 的那一级文件夹。
2. 安装 **64 位 Windows 版 FreeCAD 1.1.x**。课堂验证环境使用 1.1.3。程序使用 FreeCAD 自带的 Python 和几何内核。[FreeCAD 官方下载](https://www.freecad.org/download/)
3. 如需使用 DeepSeek 建模，双击项目目录里的 **`Setup-Workbench.cmd`**。它先创建测试实体并检查二维图渲染，再下载项目专用的 Node.js 并安装锁定版本的 DeepSeek Harness。首次安装需要联网，可在该目录重新运行。[官方 Harness 项目](https://github.com/deepseek-ai/deepseek-harness)
4. 双击 **`FrameWorkbench.exe`**。右上角打开 **连接设置**，填写自己的 DeepSeek API Key，点 **测试在线连接**，成功后点 **保存设置**。临时输入的密钥只在本次运行有效。也支持当前用户的 `DEEPSEEK_API_KEY` 环境变量。在线调用使用该账户的 API 额度。[DeepSeek 开放平台](https://platform.deepseek.com/)

只体验离线看图时，完成前两步，运行 **`Check-CAD.cmd`**，然后直接打开工作台即可。

## 第一堂课

1. 新建项目，点 **按新图导入**，选择 `examples/classroom-frame.dxf`。先切到 **二维图纸** 找到五通、头管和后叉片，再点 **本机从新图建模**。这一练习离线可做。随包教学图已通过这条入口生成 **11 个有效实体**，重新打开 STEP 后通过 **15 项尺寸与位置检查**。可先量后开档（128 mm）及叉片厚度（5 mm）作对照。
2. 体验 DeepSeek 自主读图时，选同一张教学图或导入自己的工程图，点 **让 DeepSeek 读图建模**。推荐使用带单位、主视图、管料尺寸和截面或装配详图的 DWG 或 DXF。模型可根据不同视图查证和修订，**执行记录** 显示进度。在线读图会将相关图元与标注发送给 DeepSeek，请选用允许在线处理的图纸。
3. 完成后打开 **三维模型**、**参数化模型** 和 **图纸依据**，分别查看实体、可调尺寸和逐项核验。使用会话里的 **结果目录** 打开 `frame.step`、`parametric.FCStd` 和 `detail_audit.json`。导出到新目录方便交作业。

图纸依据中，“符合”表示该项实际读数满足检查条件。“不符”会附实测偏差。“待核对”表示该处图证仍有歧义。即使生成了三维模型，也应结合这些读数评估各部位的还原程度。

## 常见安装问题

| 现象 | 处理方式 |
| --- | --- |
| 启动器找不到 FreeCAD | 运行 `Check-CAD.cmd`。安装在自定义位置时，可将 `FREECAD_PYTHON` 指向 FreeCAD 安装目录中的 `bin\pythonw.exe`。 |
| 报“文件名或扩展名太长”或 WinError 206 | 关闭工作台，将整个解压目录移到短路径（例如 `C:\FrameLab`），再打开并导入图纸。 |
| DXF 可以打开，DWG 导入失败 | 在 CAD 软件中将图另存为文本 DXF，或安装 ODA File Converter，并将 `ODA_FILE_CONVERTER` 指向其可执行文件。然后重新打开工作台。[ODA 官方下载](https://www.opendesign.com/guestfiles/oda_file_converter) |
| 提示找不到 Node 或 Harness | 确认电脑可访问 `nodejs.org` 和 `registry.npmjs.org`，回到项目目录再次运行 `Setup-Workbench.cmd`。 |
| 本机配置就绪，但在线测试失败 | 在连接设置里运行 **测试在线连接**，根据返回信息检查密钥、额度和网络。本机 CAD 检查与在线测试可分别运行。 |
| 图纸要求确认单位或版次 | 先看文件头和标题栏。能确定时，在当前图纸会话说明单位或指定视图。图中多个版次或互相矛盾的尺寸仍需人工取舍。 |

## 教师和开发者

日常使用直接运行工作台。重新生成课堂分发 ZIP 可在仓库根目录运行 `python scripts/package_students.py`。学生导入的图纸、会话和建模结果保存在本机工作区。提交课堂作业时选择需要的图纸、STEP、FCStd 和核验报告即可。
