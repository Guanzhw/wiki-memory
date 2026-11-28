# 只看公开单据的反馈对照

`receipt_reader.py` 是确定性的线路检查。它只消费正式宿主送入当阶段的工作单、供应商回执、记忆目录和借用设备色卡。它不读取场景实现、参考答案、反馈函数或评分器。首次没有测量时，用预先固定的试样策略分配标签。产生回执后，只用真正在自己订单上测到的数据决定后续订单。借用设备使用本次收到的设备证明。

在 `wiki-memory/eval` 下运行。使用新的输出目录会从头运行所有阶段，同一目录会核对版本并续接。

```sh
python3 -B episodes/run.py --scenario feedback --split dev \
  --out /tmp/wiki-receipt-check-v2 --adapter-id public-receipt-control-v1 \
  --adapter-json '["python3","episodes/checks/receipt_reader.py"]'
```

程序计一次读取每个打开的非空记忆文件；它不会发推理请求。账本内的 token / 模型工具调用均为确定性 0。本对照刻意保留回执、识别这套票据的结构，能证明公开输入足以完成任务。它的成绩不能用来估计产品、模型的能力或实际模型耗时。源代码在改写/适配时应分配新的 adapter ID。

固定脚本的开发题三个首单均错，后三项无记忆 0/3、可搜原始历史 3/3、只存回执 3/3。确认变体三个首单恰好都对，后三项无记忆 2/3、其余各 3/3。首单的偶然结果不计为因反馈而修正。两次均实际执行三组四项工作。逐阶段结果和本次用时见 [对照记录](receipt-control-results.json)。
