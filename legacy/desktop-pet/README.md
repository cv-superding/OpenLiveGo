# 大肥鱼桌面宠物

历史桌宠仅供源码开发兼容，不是直播组件，也不属于普通 Windows 使用包。本页路径均相对项目根目录。Python 版双击 `legacy/desktop-pet/pet.bat` 启动，仍使用项目根目录的 `dafeiyu-vtuber/.venv` 和 `assets/`。透明无边框窗口，按住拖动，右键出菜单。

Go 版入口为 `legacy/desktop-pet/Pet-Go.bat`，支持原有命令行参数；缺少桌宠 EXE 时会显式调用 `tools/windows/Build-Go.bat --with-pet`。桌宠产物单独位于 `build/legacy/desktop-pet/OpenLiveGo-pet.exe`，默认 `tools/windows/Build-Go.bat` 只构建项目根目录的直播程序 `OpenLiveGo.exe`。直接运行桌宠 EXE 时请用 `-root` 指向项目根目录。

## 形象（已定稿）

`assets/chibi/chibi_base.png` — 760×760 RGBA 透明底。

**这个文件是 `assets/frames2/breath/0001.png` 的拷贝**，也就是说静态形象就是动作视频的首帧。

### 为什么这么做

早期版本用 ImageGen 单独生成静态立绘（1013×1536，浅亮蓝），
而动作视频用 VideoGen 生成（深蓝偏紫）。结果是：

- 默认状态和播动作时**发色不一样**
- **大小比例不一样**，切换时会跳

根因是**两个不同模型的色彩倾向和构图习惯不同**，调参数解决不了。

改成直接用视频首帧当静态图后，`np.array_equal` 验证逐像素相同，切换完全无缝。

代价是画质受视频分辨率限制（720P），不如单独生成的立绘精致。

备份：`assets/chibi/backup/chibi_imagegen_1104.png`（单独的 ImageGen 版本）。

特征清单（如需重新生成）：
- Q 版三头身全身像，深蓝偏紫渐变长发
- 头顶白色蕾丝发带 + 呆毛 + 小鲸鱼发饰
- 大蓝眼睛
- 头两侧毛绒质感的鲸鱼耳鳍
- 身后右侧鲸鱼尾巴（倒 V 形尾鳍）
- 深蓝水手裙 + 白色泡泡袖 + 蕾丝裙摆
- 绿色缎带腰带、白袜、深蓝玛丽珍鞋

### 生产流水线

1. **ImageGen** 生成（image-to-image，纯白背景，1024×1536）
2. **rembg** u2net 抠图
   ```python
   remove(im, session=new_session('u2net'), alpha_matting=True,
          alpha_matting_foreground_threshold=250,
          alpha_matting_background_threshold=15,
          alpha_matting_erode_size=6)
   ```
3. **alpha bleeding** — 透明区 RGB 也染成发色，否则缩放后边缘渗白
   ```python
   a[al == 0, :3] = ref          # ref 取不透明蓝发的均值
   semi = (al > 0) & (al < 250)  # 半透明边缘做预乘
   a[semi, c] = orig * t + ref[c] * (1 - t)
   ```
4. 裁 bbox 保存

定稿备份在 `assets/chibi/backup/`。

## 动作

### 程序动作（15 个，纯几何变换）

| 动作 | 实现 |
|---|---|
| 呼吸 | 缩放 ±0.6% 正弦 |
| 点头 | Y 轴 6px |
| 摇头 | X 轴 7px |
| 弹跳 | 抛物线 + 落地压扁 |
| 摇摆 | 旋转 ±2.5° |
| 转圈 | 60 帧转满 360° |
| 脉冲 | 缩放 ±6% |
| 抖动 | 随机 ±2.5px |
| 漂浮 | Y 轴 8px 慢摆 |
| 害羞 | 透明度 0.78 |
| 睡着 | 缩小 + 倾斜 + 半透明 |
| 生气 | X 轴高频震 |
| 开心 | 两次小跳 |
| 惊讶 | 瞬间放大 12% |
| 探头 | 上移 + 放大 |

锚点在底部中心，缩放旋转都绕这里，不会飘。空闲 6~13 秒随机换一个。

**局限**：不会改变肢体姿势。抬手、比心、跳舞做不出来。

### AI 视频动作（15 个，真肢体动作）

链路已经跑通，全部 15 个动作都已生成并抠像完毕。

| 目录 | 名称 |
|---|---|
| `breath` | 待机呼吸 |
| `sleep` | 小憩沉眠 |
| `walk_in_place` | 原地踏步 |
| `happy_jump` | 开心跃动 |
| `shy` | 害羞捂脸 |
| `tsundere` | 傲娇生气 |
| `dragged` | 被拎起来 |
| `curtsy` | 屈膝礼仪 |
| `stretch` | 伸个懒腰 |
| `spin360` | 转圈展示 |
| `yawn` | 打哈欠 |
| `look_around` | 东张西望 |
| `elegant_dance` | 优雅女仆舞 |
| `sway_dance` | 轻快摇摆舞 |
| `bubbles` | 吐泡泡 |

**生产步骤**（脚本：`tools/normalize_actions.py`）：

1. **合成绿幕首帧** — 1920×1080 纯绿 `#00FF00`，头顶 20% / 脚底 85% / 水平居中
2. **VideoGen** 图生视频（720P / 5 秒 / 121 帧）
3. **归一化处理**
   ```bash
   python tools/normalize_actions.py
   ```
   每帧按顺序做四件事：
   - `crop=iw-140:ih-70:140:70` 切掉左上角「AI生成」水印
   - `colorkey=0x00FF00:0.28:0.02` + `despill=type=green:mix=0.7` 抠绿去绿溢
   - **用首帧（标准站立）的 bbox 作为整段统一裁剪窗口**，不能每帧各自算，
     否则动作一变窗口就跳，播起来会抖
   - 按首帧站立高度缩放到 620px，脚底对齐到 760×760 画布底边往上 40px
4. **PNG 序列播放** — `assets/frames2/<动作名>/*.png`，`legacy/desktop-pet/pet.py` 的 `Clip` 类逐帧贴图

**第一版踩的坑**：用固定 `crop=1040:640:120:60` 处理全部 15 个视频。
但每个视频是单独生成的，人物在画幅里的位置和大小都不同，固定裁剪必然错位——
表现出来就是「大小不对」和「抠不干净」（其实是裁偏了，绿背景被当成人物的边缘留下）。
改用首帧 bbox 定标后，15 个动作的裁剪窗口统一为 `(324,52,676,566)`，缩放都是 1.21x。

**为什么不用 webm**：`libvpx-vp9` 编不出 alpha。试过 `colorkey→yuva420p`，
`ffprobe` 仍报 `pix_fmt=yuv420p`。PNG 序列是唯一可靠的透明视频方案。

**懒加载**：1815 张 PNG 全预载要 21 秒。改成只在播放某个动作时才读它的帧，
启动降到 0.18 秒，单动作首次播放预载约 1.5 秒。

**存储**：`assets/raw_videos/` 49MB（原始 mp4）+ `assets/frames2/` 约 500MB（PNG 序列）。

**已知缺陷**：image-to-video 会重绘形象（头发变松、裙长变化），各段之间略有差异。

**成本**：5 秒约 50~100 积分，15 个共 750~1500。

## 试过但失败的方案

| 方案 | 结果 |
|---|---|
| pywebview / WebView2 | 窗口卡死，`E_NOINTERFACE`，画面纯色 |
| tkinter 色键透明 | 抗锯齿边缘被合成成色键色，留一圈品红线 |
| 软抠图（按背景距离算 alpha） | 深色区域被误判成半透明 |
| 泛洪填充抠毛绒边缘 | 渐变背景堵住通道，大片残留 |

**最终方案**：PyQt6 `WA_TranslucentBackground`（per-pixel alpha）+ rembg 抠图。

## 目录

```
legacy/desktop-pet/pet.py       Python 主程序
legacy/desktop-pet/pet.bat      Python 启动脚本（纯 ASCII，不能写中文）
legacy/desktop-pet/Pet-Go.bat   Go 开发兼容启动脚本
build/legacy/desktop-pet/       可选 Go 桌宠产物
assets/chibi/chibi_base.png     定稿形象
assets/chibi/backup/            形象备份
assets/frames/<动作名>/*.png    AI 生成的动作序列
assets/prompts/                 动作提示词库 + 抠像脚本
assets/actions/*.webm           dsh-pet 的 109 个动作（形象不同，右键可选）
```
