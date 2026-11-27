# T5 归一化/风控/联系人/编码收敛

- 阻塞: T4
- 归属文件: core/bili.py, core/engine.py, tests/protocol/test_bili_normalize.py
- 不碰: server.py(留给 T6)、web/

## 收敛项
1. bili.normalize_task_buyers(buyers, legacy_buyer=None, max_n=MAX_BUYERS) -> list
   dict 包成 list; 剔除非 dict; 空则回落 legacy_buyer; 按 id 再去 personal_id 去重; 保序;
   超限抛 ValueError(含 单订单最多 N 位观演人); 空结果抛 ValueError(含 请至少选择一位观演人)。engine.start 改用它。
2. 风控判定唯一化: 删除 engine 退避里的字符串启发式, 类别只来自 bili 的 category; 曲线不变。
3. bili.resolve_contact(deliver_cfg, buyers) -> dict: 联系人回落唯一实现, 删掉 engine 与 build_deliver_info 两处拷贝;
   打码与 11 位手机号校验移入此处, 统一抛 ValueError。
4. 风控类别清单单一定义: engine 里的 FATAL_CATEGORIES 与退避用的类别集合改为从 bili 导入(或 bili 提供 is_fatal(category) 与 is_backoff(category)), 并加一条契约断言: engine 不再自己列举类别名。
5. 编码: ENCODE 不再 import 期固化, 改为 BiliClient(encode=None) 构造期解析(参数 > 环境变量 > 默认 json), 默认行为不变。

## 验收
- 全测试绿; normalize_task_buyers 覆盖 dict / 含 None / 含字符串 / 字符串与 int id 混排 / 超过 6 位 / 全空。
- grep 证明: buyers 归一化只剩 bili 一处; engine 内无中文风控关键词表; 联系人回落只剩 resolve_contact。
