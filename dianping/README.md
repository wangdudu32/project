# 大众点评中评与差评采集

用 Python 和 uiautomator2 操作已授权的 Android 手机或模拟器。程序在大众点评 App 内搜索门店，核对店名，依次读取中评和差评，并把完整的主评写入本地 JSON 文件。支持单店采集、按名单批量处理和中断后续跑。

默认保留最近 6 个月的评论。商家回复和用户追评不计入主评。请只处理有权使用的数据，妥善保管评论、昵称和设备页面。

## 环境准备

需要 Python 3.10 或更高版本、Android SDK Platform-Tools 提供的 `adb`，以及已安装大众点评的 Android 设备。以下命令从仓库根目录开始，适用于 Linux 和 macOS 的 Bash。

```bash
cd dianping
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
adb devices -l
python main.py --help
```

打开手机的 USB 调试并允许当前电脑连接。确认设备状态为 `device`，在手机上登录大众点评，选好城市并保持屏幕解锁。下面以 `emulator-5554` 为例，请换成设备列表第一列的序列号。程序会重启大众点评，运行期间请避免手动切换页面。

## 采集一家店

示例店名为虚构名称。实际使用时请填写 App 内能搜索到的门店名，尽量包含分店名。

```bash
python main.py --device emulator-5554 --shop "示例咖啡馆"
```

每确认一条完整评论，程序就更新 `output/示例咖啡馆.json`。可以在采集过程中打开该文件。常用参数如下。

| 参数 | 作用 |
| --- | --- |
| `--months 3` | 只保留最近 3 个月的评论，包含截止日。无法确定日期的评论会跳过 |
| `--all` | 采集全部日期，包括无法确定日期的评论。指定此项时忽略 `--months` |
| `--out output/result.json` | 自定义单店结果路径 |
| `--resume 文件路径` | 读取单店进度，保留原文件。该路径须与结果路径不同 |
| `--debug` | 显示评论展开过程、页面文件位置和异常堆栈 |

按 `Ctrl+C` 可中断采集。已有进度时，日志会给出 `.partial.json` 路径。续跑时保持店名和时间范围一致，将示例路径换成日志中的实际路径。

```bash
python main.py --device emulator-5554 --shop "示例咖啡馆" \
  --resume "output/示例咖啡馆.进度编号.partial.json"
```

续跑会重新核对门店、分类、列表顺序和数量，复用能匹配到的完整正文。重采已有结果时，新数据先写入同目录的 `店名.采集中.json`，整店核对通过后才替换旧结果。

## 按名单批量采集

参考 [task.example.txt](task.example.txt)，将真实店名按每行一家写入 UTF-8 文件 `task.txt`。空行会自动跳过。已有名单时直接使用原文件。

```bash
cp -n task.example.txt task.txt
# 编辑 task.txt，替换其中的示例店名
python main.py --device emulator-5554 --task-file task.txt --all
```

程序在同一设备上依次处理门店。单店失败会记录原因并继续下一家。中断后重新执行同一命令，已完成且文件校验通过的门店会跳过。批量模式自动管理结果和断点，不接受 `--out` 或 `--resume`。

| 路径 | 内容 |
| --- | --- |
| `output/task/店名.json` | 按页面顺序排列的完整主评。文件名重复时追加原名单行号 |
| `output/task/.batch/` | 各店进度、待核对的预览和完成记录 |
| `output/task/批处理汇总-all.txt` | 成功数量和失败原因。按时间范围采集时后缀为 `6m` 等 |

输出目录取名单文件名，例如使用 `shops.txt`，结果会写到 `output/shops/`。退出码为 `0` 表示全部成功，`1` 表示采集失败或部分失败，`130` 表示手动中断。

## 结果示例

结果是 UTF-8 编码的 JSON 数组。下面仅展示常用字段。页面没有提供的字段可能为 `null`。未展开的预览只保存在进度文件中。

```json
[
  {
    "shop_name": "示例咖啡馆",
    "filter_tab": "中评",
    "user_name": "示例用户",
    "review_text": "饮品不错，等待时间有点长。",
    "review_tags": [],
    "publish_time_raw": "2026年6月6日",
    "publish_time": "2026-06-06"
  }
]
```

## 排查问题

- **出现验证页面**时，在手机上手动完成验证。程序每 2 秒检查一次，验证结束后继续。
- **ADB 断线**时，检查数据线和调试授权。程序每 5 秒检查原设备，重新连接后会再次核对门店。
- **数量对不上**时，程序会对少读的分类小步复查一次。若仍有差额，查看日志和进度文件旁的首屏、结束页 XML。
- **App 改版后无法定位控件**时，在目标页面运行下面的命令。对照 [控件定义](dianping_selectors.py) 和 [页面解析逻辑](crawler/parser.py) 检查。XML 可能包含个人信息，请勿公开原始文件。

```bash
python dump_ui.py --device emulator-5554 --out output/dumps/page.xml
```

## 开发与测试

[命令行入口](main.py) 将任务交给 [单店调度](crawler/runner.py) 或 [批处理](crawler/batch.py)。[评论采集](crawler/reviews.py) 处理列表滚动、全文核对和去重，[存储模块](crawler/storage.py) 负责结果和断点。

测试使用模拟设备和脱敏的 XML 样例，可在没有手机的情况下运行。

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```
