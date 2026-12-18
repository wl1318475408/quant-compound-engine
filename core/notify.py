# -*- coding: utf-8 -*-
"""微信推送通道：Server酱 / PushPlus / 企业微信机器人（HTTPS，零第三方依赖）

配置存在 data/notify.json，按手机号隔离，只填一个通道即可：
    {"13900002222": {"serverchan": "SCT...", "pushplus": "token", "wecom": "webhook或key"}}

三个通道怎么选：
  - Server酱  https://sct.ftqq.com      免费版每日条数有限，配置最简单（SendKey）
  - PushPlus  https://www.pushplus.plus 免费额度更宽松（token）
  - 企业微信机器人：群机器人 webhook（消息进企业微信，可在微信插件里看）
"""
# ↑ 上面三引号包起来的是「模块文档字符串」（docstring），相当于 Java 的 Javadoc，只用于说明，不参与运行，保留原样。
# ↑ 第一行 "# -*- coding: utf-8 -*-" 是编码声明，告诉 Python 用 UTF-8 读取本文件，保证中文不乱码，必须放第一行。
import json  # 导入标准库 json：负责「Python 字典」与「JSON 字符串」互相转换（类似 Java 的 Jackson / Gson）
import threading  # 导入标准库 threading：提供线程与锁，这里的 threading.Lock 类似 Java 的互斥锁（synchronized 锁，注意它不可重入）
import urllib.parse  # 导入标准库 urllib.parse：负责把字典编码成 a=1&b=2 的表单字符串（类似 Java 的 URLEncoder）
import urllib.request  # 导入标准库 urllib.request：负责发 HTTP/HTTPS 请求（类似 Java 的 HttpURLConnection / HttpClient）

from .store import Store  # 从「当前包」core 的 store 模块里导入 Store 类；前面的点 . 表示同级/当前包（类似 Java 同包直接 import core.Store）

_store = Store("notify.json")  # 模块级全局变量：创建 Store 对象，数据文件是 data/notify.json，用来按手机号保存推送配置（类似 Java 的 static final 单例字段）
_lock = threading.Lock()  # 模块级全局锁：保证多线程同时保存配置时不会互相覆盖（with _lock 会加锁/释放，类似 Java 的 synchronized 块）
UA = "Mozilla/5.0 QuantCompound/1.2"  # 常量：发送 HTTPS 请求时附带的 User-Agent 请求头，很多服务端会检查这个头


def get_config(phone):  # 定义函数：取某个手机号的推送配置；phone 是手机号字符串。def 相当于 Java 方法声明，冒号 : 相当于左大括号 {，Python 用缩进代替大括号
    return _store.get(phone) or {}  # 调用 Store.get 读取该手机号对应的配置：实参 phone 是要查的手机号，第二个参数 default 未传所以默认 None；or 表示「左边为空/假就取右边」，即没有配置时返回空字典 {}（空字典类似 new HashMap<>()）


def mask(s):  # 定义函数：把密钥/配置串打码，只露出头尾几位，避免页面明文泄露；s 是待打码的原始字符串
    s = str(s or "")  # 先把入参转成字符串：s or "" 表示 s 为 None/空串时先取空串，再用 str() 转成字符串（类似 Java 的 String.valueOf，None 即 null）
    if not s:  # if 条件判断：not 是逻辑取反（类似 Java 的 !）；字符串为空时条件成立，进入缩进的代码块
        return ""  # 空字符串原样返回空字符串
    if len(s) <= 8:  # 调用 len(s) 取字符串长度（类似 String.length()）；长度不超过 8 时走这个分支
        return s[:2] + "***"  # 切片 s[:2] 取前 2 个字符（类似 substring(0, 2)）；+ 拼接字符串（同 Java 的 +）；后面拼上三个星号
    return s[:4] + "*" * max(0, len(s) - 8) + s[-4:]  # 长度超过 8：s[:4] 取前 4 位；"*" * n 是字符串重复 n 次（相当于循环拼 n 个星号）；max(0, len(s) - 8) 取「长度-8」与 0 的较大值（至少 0 个，不会为负）；s[-4:] 切片取倒数第 4 位到结尾的 4 位；最后用 + 全部拼起来


def public_config(phone):  # 定义函数：返回给前端页面展示的「脱敏后」推送配置（绝不回传明文密钥）；phone 是手机号
    c = get_config(phone)  # 调用上面的 get_config 读取该手机号的完整配置字典 c（没有配置时是空字典）
    return {  # return 返回一个「字典字面量」（{} 形式，类似 Java 的 new HashMap<String, Object>()），每个元素是 "键": 值，逗号分隔
        "serverchan": mask(c.get("serverchan")),  # 键 "serverchan"：c.get("serverchan") 从配置字典取 Server酱 的 SendKey（取不到返回 None，类似 Map.get），再调用 mask 打码
        "pushplus": mask(c.get("pushplus")),  # 键 "pushplus"：取 PushPlus 的 token 并调用 mask 打码
        "wecom": mask(c.get("wecom")),  # 键 "wecom"：取企业微信机器人的 webhook 或 key 并调用 mask 打码
        "enabled": bool(c.get("serverchan") or c.get("pushplus") or c.get("wecom")),  # 键 "enabled"：三个通道用 or 串起来（or 会短路，返回第一个「真」值），再用 bool() 转成布尔值（类似 Boolean），即只要配了任意一个通道就是 true
    }  # 字典字面量结束（Python 靠缩进和括号识别结束，不需要分号）


def save_config(phone, data):  # 定义函数：保存某个手机号的推送配置并返回脱敏后的配置；phone 是手机号，data 是前端提交上来的配置字典
    with _lock:  # with 语句：进入时给 _lock 加锁，离开代码块时自动释放锁（相当于 Java 的 synchronized 块；with 整体也类似 try-with-resources 自动释放资源）
        cur = dict(get_config(phone))  # 先读出旧配置，并用 dict(...) 复制一份新字典（类似 new HashMap<>(旧配置)），避免直接改动缓存里的原对象
        for k in ("serverchan", "pushplus", "wecom"):  # for 循环遍历元组里的三个通道键名（元组 () 类似不可变数组/record；for...in 类似 Java 的增强 for-each）
            if k in data:  # in 运算符：判断键名 k 是否在字典 data 里（类似 Java 的 Map.containsKey）；只有前端提交了的字段才处理
                v = str(data.get(k) or "").strip()  # data.get(k) 取值（取不到为 None），or "" 把 None/空值变成空串，str() 转字符串，.strip() 去掉首尾空格（类似 String.trim()）
                if v:  # 非空字符串在 Python 里算「真」，所以这里表示「去掉空格后还有内容」
                    cur[k] = v  # 字典赋值：把新值写入键 k（类似 Map.put(k, v)）
                else:  # 否则（前端传了空串，表示要清空这个通道）
                    cur.pop(k, None)  # pop 从字典删除键 k；第二个实参 None 是默认值，表示键不存在时也不报错（类似 Map.remove）
        _store.set(phone, cur)  # 调用 Store.set 把更新后的配置写回磁盘：第 1 个实参 phone 是键（手机号），第 2 个实参 cur 是要保存的配置字典
    return public_config(phone)  # 缩进退回说明已离开 with 块（锁已释放）；调用 public_config 返回脱敏后的配置：实参 phone 是手机号


def _post_json(url, payload):  # 定义私有函数（前导下划线是约定，表示模块内部使用）：向 url 发 POST 请求，payload 是要作为请求体的字典（转成 JSON）
    body = json.dumps(payload, ensure_ascii=False).encode()  # 调用 json.dumps 把字典序列化成 JSON 字符串：实参 payload 是要转的字典，ensure_ascii=False 表示中文原样输出不转成 \uXXXX；.encode() 把字符串转成 UTF-8 字节数组 bytes（类似 String.getBytes）
    req = urllib.request.Request(url, data=body, method="POST")  # 构造 HTTP 请求对象：实参 url 是目标地址，data=body 是请求体字节（必须放在此才会是 POST 带 body），method="POST" 指定请求方法
    req.add_header("Content-Type", "application/json")  # 调用 add_header 添加请求头：第 1 个实参是头名，第 2 个实参是头值；这里告诉服务端请求体是 JSON 格式
    req.add_header("User-Agent", UA)  # 再添加请求头：User-Agent 的值用前面定义的常量 UA
    with urllib.request.urlopen(req, timeout=8) as r:  # 调用 urlopen 真正发请求：实参 req 是请求对象，timeout=8 表示 8 秒超时；with ... as r 类似 Java 的 try-with-resources，块结束自动关闭连接；r 是响应对象
        return r.read().decode("utf-8", "ignore")[:300]  # r.read() 读出响应字节；.decode("utf-8", "ignore") 按 UTF-8 解码成字符串并忽略非法字节（第二个实参 "ignore" 是错误处理方式）；切片 [:300] 只取前 300 个字符作为返回值


def _send_serverchan(key, title, body):  # 定义私有函数：用 Server酱 通道推送一条消息；key 是 SendKey，title 是标题，body 是正文
    url = "https://sctapi.ftqq.com/%s.send" % key  # 拼接请求地址：%s 是占位符，% key 把 SendKey 填进去（类似 String.format 或 Java 的字符串拼接）
    data = urllib.parse.urlencode({"title": title[:32], "desp": body}).encode()  # 调用 urllib.parse.urlencode 把字典编码成 a=1&b=2 的表单串：title 切片 [:32] 只取前 32 个字符（Server酱对标题长度有限制），desp 是正文；最后 .encode() 转成字节（默认 UTF-8）
    req = urllib.request.Request(url, data=data, method="POST")  # 构造请求对象：实参 url 目标地址、data=data 表单字节请求体、method="POST" 请求方法
    req.add_header("Content-Type", "application/x-www-form-urlencoded")  # 添加请求头：内容类型是 URL 编码的表单
    req.add_header("User-Agent", UA)  # 添加请求头：User-Agent 用常量 UA
    with urllib.request.urlopen(req, timeout=8) as r:  # 发请求：实参 req 请求对象、timeout=8 八秒超时；with 结束自动关闭响应连接；r 是响应对象
        txt = r.read().decode("utf-8", "ignore")  # 读出响应字节并按 UTF-8 解码成文本字符串 txt（忽略非法字节）
    if '"code":0' not in txt.replace(" ", ""):  # txt.replace(" ", "") 先去掉所有空格（防返回的 JSON 里冒号后带空格）；not in 表示「不包含该子串」，即 code 不是 0 视为失败
        raise RuntimeError("Server酱返回：%s" % txt[:120])  # raise 抛出异常（类似 Java 的 throw new RuntimeException），消息里带上响应前 120 个字符
    return "ok"  # 校验通过，返回固定字符串 "ok"（缩进已退回，with 块已结束）


def _send_pushplus(token, title, body):  # 定义私有函数：用 PushPlus 通道推送消息；token 是用户 token，title 是标题，body 是正文
    r = _post_json("https://www.pushplus.plus/send",  # 调用上面定义的 _post_json 发 JSON 请求：第 1 个实参是 PushPlus 的发送接口地址
                   {"token": token, "title": title, "content": body, "template": "txt"})  # 第 2 个实参是请求体字典：token 是用户凭证、title 是标题、content 是正文内容、template="txt" 指定纯文本模板
    if '"code":200' not in r.replace(" ", ""):  # 把返回文本去空格后检查是否包含 "code":200；PushPlus 约定 200 代表成功
        raise RuntimeError("PushPlus返回：%s" % r[:120])  # 不成功则抛 RuntimeError，并带上返回内容前 120 个字符
    return "ok"  # 成功返回 "ok"


def _send_wecom(hook, title, body):  # 定义私有函数：用企业微信群机器人推送消息；hook 可以是完整 webhook 地址，也可以只填 key；title 是标题，body 是正文
    # 用圆括号把赋值语句括起来，跨多行书写（圆括号内可以换行，也可以写行尾注释）
    url = (hook if hook.startswith("https://") else  # 条件表达式（类似 Java 的「条件 ? 值1 : 值2」）：hook.startswith("https://") 判断是否以 https:// 开头，是则用 hook 本身
           "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=%s" % hook)  # 否则把 hook 当作 key 拼进企业微信固定的 webhook 接口地址（%s 用 % hook 填入）
    r = _post_json(url, {"msgtype": "text", "text": {"content": title + "\n" + body}})  # 调用 _post_json 发请求：第 1 个实参 url 是最终地址；第 2 个实参是请求体字典，msgtype="text" 表示文本消息，"text" 里嵌套字典，content 是「标题 + 换行符 \n + 正文」（+ 拼字符串）
    if '"errcode":0' not in r.replace(" ", ""):  # 返回文本去空格后检查是否包含 "errcode":0；企业微信约定 errcode 为 0 才算成功
        raise RuntimeError("企业微信返回：%s" % r[:120])  # 失败则抛异常并带返回内容前 120 个字符
    return "ok"  # 成功返回 "ok"


def send(phone, title, body):  # 定义函数：向该手机号所有已配置的通道推送消息；phone 手机号，title 标题，body 正文
    """向该用户所有已配置通道推送，返回每个通道的结果"""  # docstring：函数说明，保留原样
    c = get_config(phone)  # 调用 get_config 取该手机号的配置字典 c：实参 phone 是手机号
    out = []  # 初始化空列表（列表 list 类似 Java 的 ArrayList），用来收集每个通道的发送结果字典
    if c.get("serverchan"):  # 如果配置里有 Server酱 的 SendKey（非空字符串为真，c.get 取不到为 None 即假）
        try:  # try 开始：类似 Java 的 try，下面代码抛出的异常会被后面的 except 捕获，不会中断整个函数
            out.append({"channel": "serverchan", "ok": True, "detail": _send_serverchan(c["serverchan"], title, body)})  # 调用 _send_serverchan 发送：实参依次是 SendKey、title、body；发送成功用 out.append 往列表追加结果字典（append 类似 ArrayList.add），channel 指明通道名、ok=True 表示成功、detail 是返回详情
        except Exception as e:  # except 类似 Java 的 catch (Exception e)，捕获任意异常并绑定到变量 e
            out.append({"channel": "serverchan", "ok": False, "detail": str(e)[:160]})  # 出错时也追加一条失败结果：ok=False，detail 是异常信息转字符串后的前 160 个字符
    if c.get("pushplus"):  # 如果配置里有 PushPlus 的 token
        try:  # try 开始
            out.append({"channel": "pushplus", "ok": True, "detail": _send_pushplus(c["pushplus"], title, body)})  # 调用 _send_pushplus 发送：实参依次是 token、title、body；成功则追加结果到 out
        except Exception as e:  # 捕获异常
            out.append({"channel": "pushplus", "ok": False, "detail": str(e)[:160]})  # 失败追加 ok=False 的结果
    if c.get("wecom"):  # 如果配置里有企业微信的 webhook/key
        try:  # try 开始
            out.append({"channel": "wecom", "ok": True, "detail": _send_wecom(c["wecom"], title, body)})  # 调用 _send_wecom 发送：实参依次是 hook、title、body；成功则追加结果到 out
        except Exception as e:  # 捕获异常
            out.append({"channel": "wecom", "ok": False, "detail": str(e)[:160]})  # 失败追加 ok=False 的结果
    return {"sent": any(x["ok"] for x in out), "configured": bool(out), "results": out}  # 返回汇总字典：sent 表示是否至少有一个通道发送成功（any 对生成器 x["ok"] for x in out 判断只要有任意 True 即为 True，类似 Java Stream 的 anyMatch）；configured 表示是否配过任意通道（bool(out) 列表非空即 True）；results 是各通道的结果列表


def test(phone):  # 定义函数：给某个手机号发一条推送测试消息；phone 是目标手机号
    return send(phone,  # 调用上面的 send 发消息：第 1 个实参 phone 是目标手机号（对应 send 的 phone 参数）
                "【复利引擎】推送测试",  # 第 2 个实参 title：测试消息的标题
                "如果你在微信里看到这条消息，说明推送通道已经打通。\n"  # 第 3 个实参 body 的第 1 段：正文，\n 是换行符
                "之后持仓触发止损/止盈阈值时，会按同样的方式提醒你。")  # 第 3 个实参 body 的第 2 段：括号内相邻的两个字符串字面量会被 Python 自动拼成一整条正文（隐式字符串拼接）
