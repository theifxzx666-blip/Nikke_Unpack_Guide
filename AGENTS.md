# AGENTS.md

给 AI 智能体的操作说明。人读 [README.md](README.md)，技能入口是 [SKILL.md](SKILL.md)。

## 项目是什么

一套从 NIKKE 客户端读取资源的工程方案，覆盖四个场景：**国际服 / 国服 × PC / 安卓**。

**是**：容器格式规格、清单与索引结构、取件算法、43 类资源的键规律、四场景差异、增量判定口径、落盘命名。

**不是**：游戏修改、私服搭建、内存注入、反汇编、绕过登录、美术二次创作。不要往这些方向扩展。

## 接手前必须知道的三条

**一、先判容器，再判端。** 容器形态决定清单与数据体（硬分叉），端只决定字节怎么搬。七桶形态是 `catalog.ndb`(NKDB) + `store.cdb`(CIDX)；缓存形态是 Addressables 明文 JSON + `cache/<hexA>/<hexB>/__data`。**容器与服名不一一对应**——国服既有七桶客户端也有 WeGame 缓存版，看目录结构，不看服名。判错的代价不对称：往错的方向找，会卡在第一步且毫无提示。

**二、键集合差不等于新增。** 两版 catalog 的键直接 diff 会得到「新增 2,747 条」这种数字，绝大部分是同一资源 hash 变了的重打包条目。必须从键里正则提业务 ID 再做集合差，同一版本实际只新增 12 个 ID。用错方法会虚报两个数量级。

**三、导出成功不等于产物正确。** UnityPy 对一批包会导出不动的模型、内容错位的 bundle、缺件的动画，三种都不报错。必须打自检数字：模型看 `objects / triangles / vertices / ratio`，要求 `ratio ≥ 1.5`；动画看通道数 > 0；拼装看 `file_offset == 已写入长度`。**看不到数字就当失败。**

## 路由表

先读 [docs/00-场景矩阵.md](docs/00-场景矩阵.md)，再按判据落到对应目录。

| 判据 | 结论 | 读这篇 |
| :--- | :--- | :--- |
| 有 `com.shiftup.patch/` 七桶，`catalog.ndb` 头是 `NKDB` | 七桶形态 | [docs/intl-pc/](docs/intl-pc/README.md) 或 [docs/intl-android/](docs/intl-android/README.md) |
| 有 `nikke_Data/runtime_data/cache` 或 `UnityCache/Shared` | 缓存形态 | [docs/cn-pc/](docs/cn-pc/README.md) 或 [docs/cn-android/](docs/cn-android/README.md) |
| 要静态表 / 数值 / 概率（关卡、角色、卡池） | 静态包链路，不走客户端容器 | [docs/common/静态数据包-两服解包.md](docs/common/静态数据包-两服解包.md) |
| 手上已有版本目录名 / 要抢版更首解 | 国际服 CDN 直拉，不需要设备 | [docs/common/版更抢跑.md](docs/common/版更抢跑.md) |
| 都不像 | 停手核对安装目录 | 本文件「接手前必须知道的三条」第一条 |

端侧判断很简单：资源在本地磁盘 → PC；要 `adb` → 安卓。服名只影响内容（键数、语种、资源是否下发），不影响算法。

## 工具

单一入口 `tools/nk.py`，子命令与 [docs/common/04-tooling.md](docs/common/04-tooling.md) 的契约对齐（当前实现了 `doctor` / `scan` / `find` / `get` / `pull` / `batch` / `cnindex` / `cnget` / `export`；`pull` 是单件取件+导出合一，`batch` 是键表批量，对应契约中的 pull 阶段）。批量必须用 `batch`，不要写 shell 循环——逐件起进程会让每件重付约 2 s 的解释器与 UnityPy 导入成本，实测 20 件差 7.1 倍。

```bash
python -c "import UnityPy, zstandard, PIL, Crypto; print('ok')"   # 依赖自查
```

执行环境是 Windows 时必做两件事：Python 子进程设 `PYTHONUTF8=1`，Git Bash 里调 adb 前 `export MSYS_NO_PATHCONV=1`。

路径含 `[` `]` `(` 时（如 `[3]Nikke`）通配符会误判，一律加引号；PowerShell 用 `-LiteralPath`。

## 硬底线

- **只读客户端**，不写入、不改 ACL、不动存档。
- **只切需要的段**。`store.cdb` 单桶 5~14 GB，绝不整桶拉。
- **不猜路径、不猜键名、不猜译名**。查不到就写「未验证」。
- **不把「待验」当「已知」**往下推。矩阵表里标待验的格子，实测前不要引用。
- **不在仓库里放二进制**：`.bundle` / `.cdb` / `.ndb` / `.pack` / `.lsc` / `.lss` / `.mpk` 都不入库。
- 不写客户端内嵌常量（`StaticData.pack` 的派生密钥材料）。
- **不把第三方成果写成自研。** 依赖、工具与参考资料统一登记在 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)；游戏自有格式（如 `NKDB`）不得表述为「自研」，参考他人交互或方案须注明来源与范围。

## 改动约定

改这个仓库时：

- **实测数字不许动。** 行数、体积、尺寸、偏移、集合差数量都是从真实文件读出来的，概算会毁掉整个方案的可信度。
- **新增结论要附证据。** 写「实测」就必须有检查手段和结果，没有就写「未验证」。
- **保留易错点。** 每条都对应一次真实返工，删掉等于让下一个人重踩。
- **标注版本与实例。** 同一个服可能有多个分发版本（例如国服 WeGame 版与官网版，缓存一个明文一个 NKAB），数字必须带版本与路径，不能混写。
- 新增条目的格式跟着所在文件走，不要引入新的标记体系。

## 已知的「文档与现实不符」记录

| 旧说法 | 实测 | 处置 |
| :--- | :--- | :--- |
| 安卓 `saus/raw` 明文命名 | 153.6.10 实为 16 B hash hex，与国际服 PC 一致 | 已在 [docs/intl-android/](docs/intl-android/README.md) 更正 |
| 国服缓存是 NKAB 密文 | WeGame 版 22,210 个 `__data` 全为明文 `UnityFS` | 改为「先读 4 字节再判」，见 [SKILL.md](SKILL.md) 铁律 1 |
| `store.cdb` 零间隙紧密排列 | 国际服五桶闭合，国服四桶有 71.8 MiB 空隙 | 已在 [docs/cn-pc/01-实测.md](docs/cn-pc/01-实测.md) §4 标注适用范围 |
| 安装示例的可链接路径、`get_si.py` 的 `SI_DIR`/`CN_CACHE`/`NAU` 写死作者本机 `F:`/`E:` 盘 | 他人 clone 后必然失败：本机已无 F 盘，`SI_DIR` 落盘与 NAU 解密两条路直接不可用；`CN_CACHE` 有 `is_dir()` 守卫但不报「未设置」 | 2026-11-13 改为环境变量可覆盖：`NIKKE_SI_DIR` / `NIKKE_CN_CAT` / `NIKKE_CN_CACHE` / `NIKKE_NAU`，默认值退到仓内相对路径；未设 `NIKKE_CN_CACHE` 时给可复制的设置提示 |
| 静态表与场景装配两处指向 `04_临时车间\脚本\*` | 该目录属内部工作区，公开仓里是死链 | 2026-11-13 改为只登记方法与入口、不写路径，并说明「脚本不在本仓库」 |
| PC 端静态表「路径不存在、不可得」 | 客户端内确无文件，但 lobby API 给 `version` + `salt1/salt2`，pack 可拉可解；实测一份 153 快照解出 **654 张** | 已改 [docs/intl-pc/01-实测.md](docs/intl-pc/01-实测.md) §7、[容器-国际服.md](docs/common/容器-国际服.md)；两服总览见 [静态数据包-两服解包.md](docs/common/静态数据包-两服解包.md) |
| 静态表「约 179 张」 | 179 是早期只解出部分表的数字；同一份 pack 内无版本后缀的当前表 **1,124 张** | 已改 02-catalog / 容器 / 01-实测 / 00-场景矩阵 四处 |
| 静态表清单 = pack 里的全部表 | 清单只代表「已导出」。实测 1,124 张当前表里 645 张从未导出；补 `<X>Record_Raw` 的 `table` 映射后 175 张直接 0 残余 | 覆盖率与口径已写入 [docs/intl-pc/01-实测.md](docs/intl-pc/01-实测.md) §7 |
| 名字走 `CharacterTable.id` → `Locale_Character.lss.[zh-CN]` 即可 | 国服 locale 有 53 个占位槽代号，名字从别的角色复制：`c909`/`c914` 互写反，`c930` 挂着 E.H. 而画面是白色动物 | 2026-12-03 改为以静态表的 `resource_id` + `name_localkey` 为绑定键，写明形态型编号不许被裸名覆盖、一模型多名字不猜；见 [静态数据包-两服解包.md](docs/common/静态数据包-两服解包.md) §4.4 |
| 落盘命名「目录名在图前、文件名留零」（`<中文名>_c<ID>_<皮肤>`，且「不要统一它」） | 2026-12-02 母库全量改为编号前置 `c<ID>_<variant>[_<类型词>]_<名字>`，一次迁 **5,476 条**（文件 4,241 / 目录 1,235），冲突 0；旧写法仍被解析器兼容 | 已改 [docs/common/03-output.md](docs/common/03-output.md) §命名四条，并补两条硬约束：「解析器必须两种都认」（迁移当天差点让 165 个角色取图全落空）与「改名前先改读取方」 |

遇到新的不一致，追加到这张表，不要只改正文。
