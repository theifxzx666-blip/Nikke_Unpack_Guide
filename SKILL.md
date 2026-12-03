---
name: nikke-unpack
description: 从胜利女神（NIKKE）客户端拆包取素材，覆盖四个场景——国际服/国服 × PC/安卓。国际服走 NKDB 清单 + store.cdb 分块（安卓用 adb dd 定点读），国服走 Addressables 明文清单 + UnityCache 目录树（NKAB 密文才需 NAU）。涉及「拆包」「解包」「取素材」「Addressables」「NKDB」「store.cdb」「NKAB」「NAU」「adb 取件」「客户端资源在哪」时使用。
agent_created: true
---

# NIKKE 客户端拆包

四个场景不是四套方案，是 **2×2**：**容器形态**决定清单与数据体格式（硬分叉），**端**只决定字节怎么搬。

容器形态**与服名不一一对应**：国际服都是七桶；国服既有七桶（官网/客户端版）也有缓存（WeGame 版与安卓）。

## 第一步：先判容器，再判端

顺序不能反。判错的代价不对称——把缓存形态当七桶，会去 `store.cdb` 找不存在的文件，卡死在第一步。

| 判据 | 七桶形态 | 缓存形态 |
| :--- | :--- | :--- |
| 目录特征 | 有 `com.shiftup.patch/{core,dp,fd,en,ja,ko,saus}` | 有 `runtime_data/cache` 或 `UnityCache/Shared` |
| 清单 | `<桶>/catalog.ndb`，魔数 `NKDB` | `com.unity.addressables/*.json`，明文 |
| 数据体 | `<桶>/chunk/store.cdb` + `.idx`（`CIDX`） | `cache/<32hexA>/<32hexB>/__data` |
| 文本表 | `saus/raw/<16B hash hex>.lsc`，**NKDB 加密** | `saus/saus/lss/*.lss`，**明文 SQLite** |
| 版本 | 安卓 `dumpsys package`；PC 只能文件指纹 | 同左 |

场景名的 `intl` / `cn` 指 **容器族**，不是服名：国服装七桶客户端时按 `intl-*` 跑。

一行自查：`python tools/nk.py doctor --scene <intl-pc|intl-adb|cn-pc|cn-adb> --root <根>`

## 铁律

1. **先读 4 字节再决定要不要解密**。`UnityFS` 直读，`NKAB` 才过 NAU。不要预设「国服就是加密的」——本机实测国服 PC 22,210 个缓存条目全是明文。
2. **只切需要的段，不整桶拉**。国际服 `store.cdb` 单桶 5~14 GB；安卓上尤其不能整桶 pull。
3. **三道断言一个都不能省**：`len(data)==original_size`、`file_offset==已写入长度`、chunk 不在 idx 立即抛。zstd 对截断帧会「成功」返回部分数据，不校验就静默出错。
4. **取键必须过滤 `(hd)`**。同名 HD/SD 并存，SD 后写覆盖 HD，症状是「所有键 0 命中」。
5. **看不到自检数字就当失败**。贴图看对象数与尺寸，模型看 `ratio ≥ 1.5`，文本看行数。UnityPy 对一批包会导出不动的模型、错位的 bundle、缺件的动画，三种都不报错。
6. **不猜路径、不猜键名、不猜译名**。查不到就写「未验证」，别写「应该」。
7. **扫全量包必须进程隔离**。实测有单个 39 KB 的包会让 UnityPy **段错误**（0xC0000005），
   `try/except` 抓不住，`Pool` 里一个 worker 崩了主进程就永远等下去——症状是「不报错、只是不动了」。
   用 `cnindex` 的分片 subprocess 模式，崩了只丢一个包并记账跳过。
8. **批量才谈效率，单件谈不了**。单件 2.6 s 里 2.05 s 是解释器 + `import UnityPy` + CIDX 解析，
   改代码优化不掉；用 `batch` 一个进程吃整份键表，20 件快 16 倍、100 件快 52 倍。
9. **先确认资源在哪个服，再动手**。两服版本不同步，同一个活动可能只在一边有
   （MARIA-n：国际服 198 个包，国服 9 条音频）。`locate` 一条命令 0.4 秒给出两服的命中数与类型构成，
   不看这个数字就开跑，等于赌运气。
10. **键表别 strip，注释只认 `# `**。国服真实存在以空格开头的对象名（` sound_hacking_active`）
    和以 `##` 开头的名字（`##_board_touchtext`）。按常规「`#` 即注释 + strip 每行」处理，
    这两种会被静默吞掉，症状是「200 个键只跑了 198 个，且首行报查不到」。
11. **「文案里没有」不等于「客户端没有」**。`.lss` 只有 Key/zh-CN 文案对，奖励数值在静态表
    （`RewardTable` 等，153 快照已解 654 张，见 `07_文本/任务与奖励/`）。判定某个数据「拿不到」之前，
    必须先把静态表翻一遍，否则会把能做的功能写进 `unavailable`（两服静态包链路见 [docs/common/静态数据包-两服解包.md](docs/common/静态数据包-两服解包.md)）。
12. **立绘是 Spine，不是 Sprite 拼图**。`char_*_uc_tex.png` 是 Spine 图集贴图，
    `00/01/02/03` 是四张不同立绘而非四块拼图。按 atlas `bounds` 硬拼出来是散落碎片
    （反例见 `06_骨骼/待机/2B_c810_00/katana_test.png`）。正确路径：`_render.html` 走 Spine 渲染。
13. **Spine 运行时只认自己的大版本，所以库里放了两套**。582 组里 570 组是 4.1.20、
    12 组是 4.0.47。4.1 播放器读 4.0 资源会报 `Region not found in atlas: xxx2 (sequence: xxx)`
    （把普通区域误读成序列帧），4.0 播放器读 4.1 资源会报 `Could not load skeleton binary`。
    现配置：`_render.html` + `_spine-player.js`（4.1）管 570 组，
    `_render40.html` + `_spine-player-4.0.js`（4.0.31）管那 12 组，
    `_render_alpha.js` 的第 4 个参数就是选哪套页面。别再试图用一套通吃。
14. **渲染驱动里的页面路径写错 = 全部静默超时**。驱动从传入 URL 取 pathname 请求页面，
    占位地址写成 `http://x/x/_render.html` 就会 404，而症状只是「每条都超时」。
    启动时先打印一行 `[自检] HTTP 200/404`，比事后猜快得多。
15. **PyInstaller 打包 GUI 用 `--console` 再隐藏控制台**。`--windowed` 下 `sys.stdout`
    为 None，pywebview 内部 print 即静默失败，表现是「进程活着但没有窗口、零异常」。
    解法：`--console` 打包 + `ShowWindow(GetConsoleWindow(), SW_HIDE)`。
16. **headless 截图别指望 alpha 通道**。给页面设全透明背景
    （`Emulation.setDefaultBackgroundColorOverride` 或 `backgroundColor:"#00000000"`）后，
    `Page.captureScreenshot` 会永久挂住（实测 60 s 不返回）；不加覆盖则出 RGB，
    或出「背景 alpha 满值带噪点」的假 RGBA。可靠做法是 `_render_alpha.js`：
    白底 + 黑底各拍一张，`a = 1-(Cw-Cb)/255, C = Cb/a` 反解。PNG 无损所以是精确反解，
    实测与 `toDataURL` 的原始结果逐像素差 0.01。
17. **大图集渲染要用 `Page.captureScreenshot`，不要 `canvas.toDataURL`**。
    4096 图集在 SwiftShader 下 toDataURL 超过 12 s 不回，随后整页变「无响应」；
    换 captureScreenshot 后同一条资源 1.5 s 出图。原 51 张卡死里有 39 张是这个原因，
    不是资源坏了。

## 快速开始

```bash
# 环境（Windows 必须，否则中文与路径双崩）
export MSYS_NO_PATHCONV=1
PYTHONUTF8=1

# 第 0 步 —— 先问「这个资源哪个服有、有多少」
python tools/nk.py locate "marian" --intl-root "D:/.../NIKKEG" --cn-root "E:/.../nikke_Data"
#   输出两服命中数 + 类型构成 + 一句话结论；只给一侧路径时另一侧明确报「未检查」

# 国际服 PC —— 单件：取件+导出一条命令
python tools/nk.py scan --scene intl-pc --root "D:/.../NIKKEG"
python tools/nk.py find --scene intl-pc --root "D:/.../NIKKEG" --bucket dp "c010_00"
python tools/nk.py pull --scene intl-pc --root "D:/.../NIKKEG" --bucket dp "<完整键>" -o x/

# 国际服 PC —— 按活动名一次搜全七桶，直接出键表（检索百毫秒级）
python tools/nk.py find "marian" --all --cat "<已解密 catalog 目录>" --keys keys.txt
#   多桶会拆成 keys_core.txt / keys_dp.txt / …，因为 batch 一次只吃一个桶
python tools/nk.py batch --scene intl-pc --root "D:/.../NIKKEG" --bucket core keys_core.txt -o out/core --jobs 4

# 国际服 PC —— 批量：一个进程吃整份键表，别写 shell 循环
python tools/nk.py batch --scene intl-pc --root "D:/.../NIKKEG" --bucket dp keys.txt -o out/
#   默认先预检 idx：清单有、本地没下载的键会在开跑前报出来
python tools/nk.py batch keys.txt --bucket dp -o out/ --skip-missing   # 只拉能拉的
python tools/nk.py batch keys.txt --bucket dp -o out/ --only "trueflavor,crust"
#   --only 是导出白名单：活动 UI 常与公共元素打在同一张图集，整包导出会带出
#   别的活动的东西。实测 22 个包 23,578 个对象里只有 508 个属于该活动。

# 国际服安卓（清单与索引拉到本地，数据体按块 dd）
python tools/nk.py pull --scene intl-adb --root "/sdcard/Android/data/com.proximabeta.nikke/files/com.shiftup.patch" --bucket dp "<键>" -o x/

# 国服（两端同法，先建索引再取）
python tools/nk.py cnindex --root "<cache 根>" -o build/cn_index.sqlite --jobs 4
python tools/nk.py cnget   --root "<cache 根>" "<32hex 或对象名>" -o x.bundle

# 国服批量：键表一行一个对象名，locate --cn-keys 可直接产出这份清单
python tools/nk.py locate "marian" --cn-root "E:/.../nikke_Data" --cn-keys cn_keys.txt
python tools/nk.py batch cn_keys.txt --scene cn-pc --root "<cache 根>" -o out/ --jobs 4 --skip-missing
#   国服预检查的是「索引里有没有这个名字」，没有 idx 可查（整文件复制，无分块）

# 立绘头像（SI）单个取图 —— 图集包，按 Sprite 名直取
python tools/nk.py find --scene intl-pc --root "D:/.../NIKKEG" --bucket dp "icons-char-si"
#   → icons-char-si(hd)_assets_all_<hash>.bundle（128²，优先用 hd）与 (sd) 同名包
python tools/nk.py pull --scene intl-pc --root "D:/.../NIKKEG" --bucket dp \
    "icons-char-si(hd)_assets_all_<hash>.bundle" -o out/si --only si_c019_00_s
#   一包 20 MB / 559 个 Sprite；--only 传代号片段即可，不传会导出全部 559 张

# 更省事：tools/get_si.py 会自己找客户端根、自己查键、自己改名落库
python tools/get_si.py c019_00              # → 资源库/10_用户层/11_角色立绘/SI立绘/si_c019_00_s_intl.png
python tools/get_si.py si_c472_00_s -o D:/tmp/si --force
# 国服独有角色（画皮/婴宁这种国际服没有的）走 --cn：单角色小包 + NAU 解密 + 取 Texture2D
python tools/get_si.py c8005_00 --cn        # → si_c8005_00_s_uc_tex.png
#   前提是该角色的图标已在国服本地缓存；命中 0 会明确报「清单有键但缓存没下载」
```

**批量是唯一有效的提速手段**。单件 2.6 s 里有 2.05 s 是解释器、`import UnityPy`（1.75 s）与
CIDX 解析（152 ms）的固定成本，逐件起进程等于每件都重付一遍。实测：20 件从 52.4 s 压到
3.2 s（16 倍），100 件从约 4.4 分钟压到 5.0 s（约 52 倍）；国服 200 件单件约 7.7 分钟，
批量 11.0 s（约 42 倍）。`--jobs` 默认 4，八进程只再快 8%。
详见 [docs/05-效率实测.md](docs/05-效率实测.md)。

依赖：UnityPy 1.25.x + zstandard + Pillow + pycryptodome；国服 NKAB 另需 NAU（.NET 8）。

## 四场景要点

### 国际服 PC

- **资源根不在安装目录**。在 `<安装目录>/Unity/com_proximabeta_NIKKE/com.shiftup.patch`；`game` 下只有 exe。最省事的定位法是读 `%LOCALAPPDATA%Low\com_proximabeta\NIKKE\Player.log` 里的 `trace GetGameResourcePath`。
- 七桶一次解密只要 2 秒，之后任意键可查。
- `.idx` 100% 覆盖物理字节（`256 + Σ(idx.size) == store.cdb`，五桶闭合）⇒ 查不到的块物理不存在，`pak_offset` 反推是死路。
- **SI 头像是图集，不是每角色一个包**：`icons-char-si(hd)_assets_all_*` / `(sd)_assets_all_*` 各只有 1 个包，内含全部 559 个 `si_c<ID>_<皮肤>_s`（128×128）。按 Sprite 名直取可行（`--only si_c019_00_s`）；用图像指纹反查「这张截图属于谁」不可行——图集是任意位置紧密打包，网格法对不上。
- 互动型/装配型场景（`spotbackground`）要还原装配再渲染，不能直接导一张图。

### 国际服安卓（ADB）

- 三条硬约束：**必须 `exec-out`**（`adb shell` 会把 dd 统计行混进 stdout）、**必须 `iflag=skip_bytes,count_bytes`**（toybox 默认按记录数）、**拼装按 `file_offset`**（不是物理偏移）。
- 清单与 `.idx` 各几 MB，先 pull 到本地解一次，再决定切哪几块。
- 按 `pos` 排序，间隔 > 32 MiB 断批，一批一次 dd，把「每块一次往返」压成「每批一次」。
- `Android/data` 权限：本机 Mi 10 Pro 可直读；国产 ROM 需 `su -c "cp … /sdcard/_t && chmod 666"`，`chmod` 不能省。

### 国服 PC / 安卓（缓存形态）

- **清单 → 缓存没有直连**。缓存目录名是随机 hash，与 bundle 名无确定关系；md5 / sha1 的各种变体实测全部不命中。**不要试图算路径**。
- 唯一可用的桥：清单 `m_InternalIds` 里 bundle 名的末尾 **32 hex**，等于包内 `<hash>.bundle` 对象名。建「对象名 → 路径」索引来反查。
- 索引是一次性成本，本机实测：22,210 包 / 8.46 GB → 132,516 个不同对象名，库 335 MB。
  真正干活约 4 分钟；吞吐会从 84 包/秒衰减到 24 包/秒，**ETA 要按滚动窗口算，别用全程均值**。
- **毒包必须隔离**：`49a8af4f…`（39 KB）单独跑就 SIGSEGV。见铁律 7，用 `cnindex` 的分片 subprocess 模式。
- 续跑去重键必须规范化（`abspath → normpath → normcase`）。`E:/x` 与 `E:\x` 是同一文件不同字符串，
  按原样比对会让续跑静默全废、每次全量重跑。
- 文本表 `.lss` 是**明文 SQLite**，直接 `sqlite3` 打开，不需要任何解密。
- 取件粒度是整文件，没有 dd、没有 4096 对齐、没有 `file_offset` 校验——难点全在「定位」。
- NAU 会停在 `Press enter`，子进程必须给空 stdin，否则永久挂起。
- 若装的是**七桶形态的国服客户端**，走上面「国际服 PC/安卓」那一节，容器完全一致。

## 版本指纹（判断「版本真的变了」）

PC 取不到 `versionName`/`versionCode`，用文件指纹：各桶 `catalog.ndb` 大小 + mtime + 键数，`store.cdb` 大小，`cache` 目录数与总字节。

魔数校验表：

| 文件 | 头 4 字节 | 判定 |
| :--- | :--- | :--- |
| `<桶>/catalog.ndb` | `4e4b4442` | `NKDB` |
| `<桶>/chunk/store.cdb` | `43424c42` | `CBLB` |
| `<桶>/chunk/store.cdb.idx` | `43494458` | `CIDX` |
| `cache/*/__data` | `556e6974` / `4e4b4142` | `UnityFS` 直读 / `NKAB` 过 NAU |
| `*.lss`（国服） | `53514c69` | `SQLi`，明文 |

## 增量判定（版更场景）

- 用 **ID 集合差**，不用键集合差。键里带内容 hash，重打包后键变，直接 diff 会虚报两个数量级。
- 正则必须允许连字符：`^[a-z-]+\(`，否则 `icons-char-si(hd)` 会被并进 `icons-char`。
- 基线必须同服同源，跨服混用会虚报新增。
- 新增与消失都要能解释。判不出来源的 ID 标 `_未定名_c<ID>_<皮肤>`，不臆造译名。
- **版更当天别等客户端下完**：目录名一到手就可以直接从 CDN 拉 catalog（不需要设备、不需要 `store.cdb.idx`），流程与实测数字见 [docs/common/版更抢跑.md](docs/common/版更抢跑.md)。chunk 按 md5 寻址，单期真实增量只有全量的百分之几（154 期：845.7 MB / 30.9 GB）。

## 文档地图

| 要做什么 | 读哪篇 |
| :--- | :--- |
| **从线索到成品的完整流程** | **[docs/07-采集工作流.md](docs/07-采集工作流.md)** |
| 不确定该走哪个场景 | [docs/00-场景矩阵.md](docs/00-场景矩阵.md) |
| 要看四场景实测样本与数字 | [docs/samples.md](docs/samples.md) |
| 国际服 PC | [docs/intl-pc/](docs/intl-pc/README.md) → [01-实测](docs/intl-pc/01-实测.md) / [02-场景装配](docs/intl-pc/02-场景装配.md) |
| 国际服安卓 | [docs/intl-android/README.md](docs/intl-android/README.md) |
| 国服 PC | [docs/cn-pc/README.md](docs/cn-pc/README.md) → [01-实测](docs/cn-pc/01-实测.md) |
| 国服安卓 | [docs/cn-android/README.md](docs/cn-android/README.md) |
| 静态包 / 数值 / 概率（国服+国际服） | [docs/common/静态数据包-两服解包.md](docs/common/静态数据包-两服解包.md) |
| 版更当天怎么最快拿到全量键表 | [docs/common/版更抢跑.md](docs/common/版更抢跑.md) |
| 容器字节结构 | [docs/common/容器-国际服.md](docs/common/容器-国际服.md) |
| 取件算法 | [docs/common/取件-国际服.md](docs/common/取件-国际服.md) |
| 43 类资源键规律 | [docs/common/02-catalog.md](docs/common/02-catalog.md) |
| 按资源类型找最短路径 | [docs/09-资源类型最佳实践.md](docs/09-资源类型最佳实践.md) |
| 第三方来源与许可 | [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |
| 落盘命名 | [docs/common/03-output.md](docs/common/03-output.md) |

## 边界

只做**读取**：不改客户端、不注入、不读进程内存、不绕过登录、不动存档。所有资源版权属 Shift Up 及相关权利方，仅用于个人研究，不再分发。
