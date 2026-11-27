# T2 传输层注入口 + 假服务端 + 协议线格式特征化

- 阻塞: 无
- 归属文件: core/httpc.py(仅加注入口), tests/support/fake_show_server.py, tests/protocol/test_bili_protocol.py
- 不碰: core/engine.py; core/bili.py 的字段拼装逻辑(除必要构造参数); server.py; web/

## 目标
1. HostClient 增加目标主机/协议/端口注入口, 默认值与现状完全一致(https + 真实域名), 使客户端可指向本地桩。
2. 用标准库 http.server 起回环桩, 让真实 BiliClient 跑在上面, 把 createV2 / prepare / pay / buyer_list 的线格式钉死。

## 必须覆盖的断言
1. createV2 请求体: buyer_info 与 deliver_info 是 JSON 字符串而非对象; timestamp = 注入的服务器时间 + 5000;
   含 deviceId/newRisk/requestSource/clickPosition(四键 x/y/origin/now); 顶层 buyer 与 tel 取第一位观演人;
   pay_money = price*count; count = 观演人数。
2. prepare 请求体: timestamp 取自校准后的服务器时间(注入假 TimeSync 偏移), 不是本机 raw 时间。
3. buyer_list 查询参数含 channel=3 与 nomask=1, 且解析出 id/name/tel/personal_id。
4. 编码分支: 默认 json 时两字段为字符串; form 分支补 csrf 且两字段仍为字符串(允许构造参数或环境变量切换)。
5. classify_error 分类: (-101,-400,100001,2)→auth; 实名/观演人/证件→buyer; 限购/已达上限→limit;
   已结束/不存在/已下架→closed; 其余→retry。
6. normalize_sku / normalize_project 字段容错(别名、票档嵌在场次内、去重)。
7. build_deliver_info: 电子票与邮寄两分支的联系人回落(addr_name/addr_tel 优先, 否则第一位观演人)。
8. 所有请求只打到 127.0.0.1(桩记录 Host 头与路径), 用例不联网。

## 验收
- python -m unittest discover -s tests -t . 全绿; 协议用例总耗时 < 20s。
- 桩用 ThreadingHTTPServer + port=0, 按路由返回预设 JSON 并记录请求体; 用例结束关闭。
- 本票是特征化, 不是重构: 不改 bili.py 现有字段拼装逻辑。
