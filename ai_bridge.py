"""OpenAI 兼容 AI 接口代理：SSRF 防护、最小字段发送、结构化解析与安全降级。"""

import hashlib
import http.client
import ipaddress
import json
import math
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from bank import checked_choice

MAX_BYTES = 1_000_000
_CGNAT = ipaddress.ip_network('100.64.0.0/10')
_LOCAL_V4 = tuple(
    ipaddress.ip_network(cidr)
    for cidr in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8')
)
_LOCAL_V6 = (ipaddress.ip_network('fc00::/7'), ipaddress.ip_network('::1/128'))

__all__ = [
    'AIError',
    'validate_config',
    'generate_moves',
    'test_connection',
    'explain_answer',
]


class AIError(ValueError):
    """可直接向用户展示的安全 AI 错误。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _redact(text, api_key=''):
    value = str(text)
    if api_key:
        value = value.replace(api_key, '***')
    return value


def _default_resolver(host, port):
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError, ValueError):
        raise AIError('无法解析 AI 接口域名') from None
    result = []
    for info in infos:
        if info and info[4]:
            ip = str(info[4][0])
            if ip not in result:
                result.append(ip)
    if not result:
        raise AIError('无法解析 AI 接口域名')
    return result


def _is_local(ip):
    networks = _LOCAL_V6 if ip.version == 6 else _LOCAL_V4
    return any(ip in network for network in networks)


def _check_ip(raw_ip, scheme, allow_local):
    try:
        ip = ipaddress.ip_address(str(raw_ip))
    except ValueError:
        raise AIError('AI 接口域名解析结果无效') from None
    check = ip.ipv4_mapped if (ip.version == 6 and ip.ipv4_mapped is not None) else ip
    if (
        check.is_link_local
        or check.is_unspecified
        or check.is_multicast
        or (check.is_reserved and not check.is_loopback)
        or check in _CGNAT
        or str(check) == '255.255.255.255'
    ):
        raise AIError('接口地址指向受限或元数据网段')
    local = _is_local(check)
    if scheme == 'http':
        if not allow_local or not local:
            raise AIError('HTTP 地址仅限开启“允许本地模型”后的本机或内网地址')
    elif not allow_local and local:
        raise AIError('HTTPS 接口默认不允许指向内网或环回地址，本机模型请开启“允许本地模型”')


def validate_config(cfg: dict, resolver=None) -> dict:
    if not isinstance(cfg, dict):
        raise AIError('请填写 AI 接口配置')
    raw_url = cfg.get('baseUrl', cfg.get('base_url'))
    if not isinstance(raw_url, str):
        raise AIError('请填写 AI 接口地址')
    base_url = raw_url.strip()
    if not 8 <= len(base_url) <= 300:
        raise AIError('接口地址长度应在 8～300 个字符之间')
    if '%' in base_url or '\\' in base_url or any(ord(ch) < 33 or ord(ch) == 127 for ch in base_url):
        raise AIError('接口地址含有非法字符')
    try:
        parts = urllib.parse.urlsplit(base_url)
        port = parts.port
    except ValueError:
        raise AIError('接口地址或端口格式不正确') from None
    scheme = parts.scheme.lower()
    if scheme not in ('http', 'https'):
        raise AIError('接口地址只支持 http:// 或 https://')
    if parts.username is not None or parts.password is not None:
        raise AIError('接口地址不能包含用户名或密码')
    if parts.fragment:
        raise AIError('接口地址不能包含 # 片段')
    if parts.query:
        raise AIError('接口地址不能包含查询参数，请把密钥填在 API Key 栏')
    host = parts.hostname
    if not host or '%' in host:
        raise AIError('接口地址缺少有效主机名')
    if port is not None and not 1 <= port <= 65535:
        raise AIError('接口端口号应在 1～65535 之间')

    allow_local = cfg.get('allowLocal', False)
    if type(allow_local) is not bool:
        raise AIError('“允许本地模型”选项格式不正确')

    effective_port = port if port is not None else (443 if scheme == 'https' else 80)
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        resolver_fn = resolver or _default_resolver
        try:
            ips = resolver_fn(host, effective_port)
        except AIError:
            raise
        except Exception:
            raise AIError('无法解析 AI 接口域名') from None
    if not isinstance(ips, (list, tuple)) or not ips:
        raise AIError('无法解析 AI 接口域名')
    for ip in ips:
        _check_ip(ip, scheme, allow_local)

    trimmed = base_url.rstrip('/')
    endpoint = (
        trimmed if trimmed.lower().endswith('/chat/completions')
        else trimmed + '/chat/completions'
    )

    api_key = cfg.get('apiKey', '')
    if api_key is None:
        api_key = ''
    if not isinstance(api_key, str) or len(api_key) > 512 or any(
        ord(ch) < 32 or ord(ch) == 127 for ch in api_key
    ):
        raise AIError('API Key 格式不正确或过长')

    model = cfg.get('model', '')
    if not isinstance(model, str):
        raise AIError('请填写模型名称')
    model = model.strip()
    if not 1 <= len(model) <= 120 or any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
        raise AIError('模型名称应为 1～120 个字符且不含控制字符')

    timeout = cfg.get('timeoutSec', 12)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise AIError('超时时间须为 3～20 秒的数字')
    if not math.isfinite(timeout) or not 3 <= timeout <= 20:
        raise AIError('超时时间须在 3～20 秒之间')
    timeout_value = int(timeout) if float(timeout).is_integer() else float(timeout)

    return {
        'baseUrl': trimmed,
        'endpoint': endpoint,
        'apiKey': api_key,
        'model': model,
        'timeoutSec': timeout_value,
        'allowLocal': allow_local,
    }


def _http_json(endpoint, headers, payload, timeout_sec, max_bytes):
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(endpoint, data=body, headers=headers, method='POST')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout_sec) as response:
            raw = response.read(max_bytes + 1)
    except urllib.error.HTTPError as error:
        code = error.code
        try:
            error.close()
        except OSError:
            pass
        if 300 <= code < 400:
            raise AIError('AI 接口不允许跳转地址') from None
        if code in (401, 403):
            raise AIError('API 密钥或接口权限不正确') from None
        if code == 429:
            raise AIError('AI 请求过于频繁或额度不足') from None
        raise AIError(f'AI 服务返回 HTTP {code}') from None
    except urllib.error.URLError as error:
        reason = getattr(error, 'reason', None)
        if isinstance(reason, (TimeoutError, socket.timeout)) or 'timed out' in str(reason).lower():
            raise AIError('AI 响应超时') from None
        raise AIError('无法连接 AI 接口，请检查地址或网络') from None
    except (TimeoutError, socket.timeout):
        raise AIError('AI 响应超时') from None
    except http.client.HTTPException:
        raise AIError('AI 接口响应中断，请稍后重试') from None
    except OSError as error:
        if 'timed out' in str(error).lower():
            raise AIError('AI 响应超时') from None
        raise AIError('连接 AI 接口失败，请检查网络') from None

    if len(raw) > max_bytes:
        raise AIError('AI 返回内容过大')
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeDecodeError, ValueError):
        raise AIError('AI 返回的不是有效 JSON') from None
    if not isinstance(data, dict):
        raise AIError('AI 返回格式不正确')
    return data


def _content_from_response(data):
    if not isinstance(data, dict):
        raise AIError('AI 返回格式不正确')
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise AIError('AI 返回缺少 choices 内容')
    message = choices[0].get('message')
    if not isinstance(message, dict):
        raise AIError('AI 返回缺少 message 内容')
    content = message.get('content')
    if isinstance(content, str):
        if not content.strip():
            raise AIError('AI 返回内容为空')
        return content
    if isinstance(content, list):
        parts = [
            item['text']
            for item in content
            if isinstance(item, dict) and isinstance(item.get('text'), str)
        ]
        joined = '\n'.join(parts).strip()
        if joined:
            return '\n'.join(parts)
    raise AIError('AI 返回内容格式不正确')


def _call_chat(vcfg, messages, max_tokens, transport):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if vcfg['apiKey']:
        headers['Authorization'] = 'Bearer ' + vcfg['apiKey']
    payload = {'model': vcfg['model'], 'messages': messages, 'max_tokens': max_tokens}
    send = transport or _http_json
    try:
        data = send(
            vcfg['endpoint'], headers, payload, vcfg['timeoutSec'], MAX_BYTES
        )
    except AIError as error:
        raise AIError(_redact(str(error), vcfg['apiKey'])) from None
    except Exception:
        raise AIError('AI 接口调用失败，请检查网络与接口配置') from None
    try:
        return _content_from_response(data)
    except AIError as error:
        raise AIError(_redact(str(error), vcfg['apiKey'])) from None


def _q_uid(q):
    values = [
        q.get('type', ''),
        q.get('stem', ''),
        q.get('options', []),
        q.get('answer', ''),
        q.get('source', ''),
    ]
    return hashlib.sha256(
        json.dumps(values, ensure_ascii=False).encode('utf-8')
    ).hexdigest()[:24]


def _extract_answers_list(content):
    decoder = json.JSONDecoder()
    tried = 0
    limit = min(len(content), 600_000)
    for index in range(limit):
        if content[index] != '{':
            continue
        tried += 1
        if tried > 800:
            break
        try:
            obj, _ = decoder.raw_decode(content, index)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get('answers'), list):
            return obj['answers']
    raise AIError('AI 未返回有效的答题 JSON')


def generate_moves(cfg: dict, questions: list[dict], transport=None, resolver=None):
    if not isinstance(questions, list) or not 1 <= len(questions) <= 20:
        raise AIError('单次 AI 对战题目数量须为 1～20')
    vcfg = validate_config(cfg, resolver=resolver)

    public_items = []
    token_map = {}
    for index, q in enumerate(questions):
        if not isinstance(q, dict):
            raise AIError('题目格式不正确')
        token = f'q{index + 1}'
        uid = _q_uid(q)
        options = q.get('options')
        options = options if isinstance(options, list) else []
        public_items.append(
            {
                'key': token,
                'type': str(q.get('type', '')),
                'stem': str(q.get('stem', ''))[:1500],
                'options': [str(option)[:200] for option in options[:10]],
            }
        )
        token_map[token] = (uid, q, options)

    system_prompt = (
        '你是答题对手“做题王”，请独立作答，不要解释。只返回一个 JSON 对象，格式为 '
        '{"answers":[{"key":"q1","answer":"A","seconds":12.5}]}。'
        '规则：单选 answer 填单个选项字母（A～J）；多选 answer 填排序后的字母组合（如 AC）；'
        '判断 answer 填“对”或“错”；填空 answer 填简短精确答案（不超过 40 字）。'
        'seconds 填预计答题秒数（数字）。每个给出的 key 各返回一项，不要编造其它 key。'
    )
    messages = [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': json.dumps({'questions': public_items}, ensure_ascii=False)},
    ]
    content = _call_chat(vcfg, messages, 1600, transport)
    answers = _extract_answers_list(content)

    moves = {}
    answered_tokens = set()
    for entry in answers:
        if not isinstance(entry, dict):
            continue
        token = entry.get('key')
        if not isinstance(token, str) or token not in token_map or token in answered_tokens:
            continue
        uid, q, options = token_map[token]
        kind = q.get('type')
        raw_answer = entry.get('answer')
        if not isinstance(raw_answer, str) or len(raw_answer) > 1000:
            continue
        answer = raw_answer.strip()
        if not 1 <= len(answer) <= 300:
            continue
        if kind in ('单选', '多选', '判断'):
            if not options:
                continue
            try:
                answer = checked_choice(answer, kind, len(options))
            except ValueError:
                continue
        elif kind not in ('填空', '简答'):
            continue

        raw_seconds = entry.get('seconds')
        seconds = None
        if not isinstance(raw_seconds, bool) and isinstance(raw_seconds, (int, float)):
            if math.isfinite(raw_seconds) and raw_seconds > 0:
                seconds = float(min(raw_seconds, 3600.0))
        if uid not in moves:
            moves[uid] = {'answer': answer, 'seconds': seconds}
        answered_tokens.add(token)

    requested = len(questions)
    answered = len(answered_tokens)
    fallback = requested - answered
    reason = '' if fallback == 0 else f'{fallback} 道题未获得有效 AI 答案，已用基准替身补足'
    return moves, {
        'requested': requested,
        'answered': answered,
        'fallback': fallback,
        'reason': reason,
    }


def test_connection(cfg: dict, transport=None, resolver=None):
    vcfg = validate_config(cfg, resolver=resolver)
    messages = [
        {'role': 'system', 'content': '只回复 JSON 对象 {"ok":true}，不要输出其它内容。'},
        {'role': 'user', 'content': 'ping'},
    ]
    start = time.monotonic()
    _call_chat(vcfg, messages, 16, transport)
    latency_ms = max(0, int(round((time.monotonic() - start) * 1000)))
    return {'ok': True, 'model': vcfg['model'], 'latencyMs': latency_ms}


def explain_answer(cfg: dict, q: dict, player_answer: str, transport=None, resolver=None):
    if not isinstance(q, dict):
        raise AIError('题目格式不正确')
    vcfg = validate_config(cfg, resolver=resolver)
    options = q.get('options')
    options = [str(option)[:200] for option in options] if isinstance(options, list) else []
    reference = str(q.get('answer', '')).replace('~', ' / ')
    detail = {
        '题型': str(q.get('type', '')),
        '题干': str(q.get('stem', ''))[:1500],
        '选项': options,
        '玩家答案': str(player_answer or '')[:1000],
        '题库参考答案': reference,
    }
    messages = [
        {
            'role': 'system',
            'content': (
                '你是耐心的考前辅导老师。请用不超过 150 字的中文通俗讲解这道题，点出易错条件或计算步骤。'
                '题库参考答案是判分依据；如果你的理解与参考答案有分歧，请写“建议对照原题出处复核”，'
                '不要声称更改判分或分数。只输出讲解正文，不要 Markdown 代码块。'
            ),
        },
        {'role': 'user', 'content': json.dumps(detail, ensure_ascii=False)},
    ]
    content = _call_chat(vcfg, messages, 400, transport).strip()
    if content.startswith('```'):
        lines = content.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith('```'):
            content = '\n'.join(lines[1:-1]).strip()
    if not content:
        raise AIError('AI 未返回讲解内容')
    return content[:1200]
