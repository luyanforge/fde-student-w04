"""青禾 W04 客户层实现：剖析、适配与对账。"""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import re
from pathlib import Path

MISSING = {'', 'NULL', '-', '无'}
MEMBER_FILE = 'crm_member_export.csv'
ORDER_FILE = 'crm_order_export.csv'
CARD_FILE = 'crm_card_export.csv'
SHOP_FILE = 'crm_shop.csv'
FILES = {'member': MEMBER_FILE, 'order': ORDER_FILE, 'card': CARD_FILE, 'shop': SHOP_FILE}
TABLES = {'member': 'members', 'order': 'orders', 'card': 'cards', 'shop': 'stores'}
KEYS = {'member': 'hy_id', 'order': 'ord_no', 'card': 'card_no', 'shop': 'shop_cd'}
LEGAL_TAGS = {'高价值', '价格敏感', '宠物', '生鲜偏好', '母婴-0到3岁', '母婴-3到6岁',
              '周末家庭', '学生', '企业团购', '流失预警', '积分达人', '门店偏好',
              '夜间购物', '会员日活跃', '小程序偏好', '银发族'}

STATUS_MAP = {'1': '活跃', '2': '冻结', '3': '注销', '0': '未激活'}
ORDER_STATUS = {'已支付': 'paid', '已完成': 'paid', '部分退款': 'paid',
                '全额退款': 'paid', '已取消': 'cancelled'}
CHANNELS = {'门店', '小程序', '商城'}
REG_CHANNELS = {'门店', '小程序', '商城', '系统导入'}
CARD_ALIAS = {'悦享卡（年）': '悦享年卡'}
CARD_TYPES = {'悦享年卡', '家庭季卡', '异业联名卡', '体验卡'}
CONTACT_LIMIT_PREFIX = ('勿发短信', '勿打电话')


def _kind(present):
    if not present:
        return 'string'
    if all(re.fullmatch(r'-?\d+', v) for v in present):
        return 'integer'
    if all(re.fullmatch(r'-?\d+\.\d+', v) for v in present):
        return 'decimal'
    return 'string'


def _date(value):
    """Parse ISO date, slash date, compact date, or datetime -> ISO date."""
    value = value.strip()
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y%m%d', '%Y-%m-%d %H:%M:%S',
                '%Y/%m/%d %H:%M:%S'):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError('INVALID_DATE')


def _cents(value):
    number = Decimal(value.strip()) * 100
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError('INVALID_MONEY')
    return int(number)


def _note_category(text):
    if text.startswith(CONTACT_LIMIT_PREFIX):
        return '触达限制'
    if any(k in text for k in ('卡', '办卡', '自提', '配送', '货到')):
        return '卡务'
    if text.startswith(('联系状态', '电话', '微信', '号码', 'VIP')) or any(
            k in text for k in ('打不通', '没接', '回复', '留微信', '下班后再问', '换班')):
        return '联系状态'
    if text.startswith(('熟客', '老客户', '客户关系')) or any(
            k in text for k in ('认识', '朋友介绍', '社区活动')):
        return '客户关系'
    return '其他'


def _split_tag(raw, delimiters, known):
    """Return (tags, notes) with original order preserved.

    A contiguous run of note fragments that starts with a 'keyword-' form and
    is followed by fragments with no independent keyword/prefix is merged into
    one complete note so in-note commas are kept.
    """
    pattern = re.compile('|'.join(re.escape(d) for d in delimiters))
    parts = [p.strip() for p in pattern.split(raw)]
    parts = [p for p in parts if p]
    tags, chunks = [], []
    for p in parts:
        if p in known:
            tags.append(p)
        else:
            chunks.append(p)
    # Merge a keyword-prefix note with its continuation fragments.
    kw = re.compile(r'^[^，。；,;/\s]{1,8}[-—]')
    notes = []
    for chunk in chunks:
        if notes and kw.match(notes[-1]) and not kw.match(chunk) and chunk not in known:
            # Join with a comma to preserve the original in-note punctuation.
            notes[-1] = notes[-1] + '，' + chunk
        else:
            notes.append(chunk)
    return tags, notes


def profile(tables, dictionary, context):
    fields, anomalies, differences = [], [], []
    for filename, table in tables.items():
        for field in table['fields']:
            values = [r['raw'][field] for r in table['rows']]
            present = [v for v in values if v not in MISSING]
            counts = Counter(values)
            kind = _kind(present)
            stat = {'source_file': filename, 'field': field, 'inferred_type': kind,
                    'total_count': len(values), 'missing_count': len(values) - len(present)}
            if 0 < len(counts) <= 30:
                stat['distribution'] = [{'value': v, 'count': n} for v, n in sorted(counts.items())]
            else:
                comparable = [Decimal(v) for v in present] if kind in ('integer', 'decimal') else present
                stat['range'] = {'min': str(min(comparable)) if comparable else None,
                                 'max': str(max(comparable)) if comparable else None}
            fields.append(stat)

        seen, duplicates = set(), []
        for row in table['rows']:
            key = tuple(row['raw'].items())
            if key in seen:
                duplicates.append(row['source_row'])
            seen.add(key)
        if duplicates:
            anomalies.append({'pattern': f'完全重复行：{len(duplicates)} 条',
                              'evidence': {'source_file': filename, 'sample_rows': duplicates[:20]}})

    members = tables.get(MEMBER_FILE, {}).get('rows', [])
    orders = tables.get(ORDER_FILE, {}).get('rows', [])
    cards = tables.get(CARD_FILE, {}).get('rows', [])
    shops = tables.get(SHOP_FILE, {}).get('rows', [])
    member_ids = {r['raw']['hy_id'] for r in members}

    orphan_rows = [r['source_row'] for r in orders if r['raw']['hy_id'] not in member_ids]
    if orphan_rows:
        anomalies.append({'pattern': f'孤儿订单：{len(orphan_rows)} 条 hy_id 不在会员表',
                          'evidence': {'source_file': ORDER_FILE, 'sample_rows': orphan_rows[:20]}})

    dec_rows = [r['source_row'] for r in orders if '.' in r['raw'].get('amt_pay', '')]
    if dec_rows:
        anomalies.append({'pattern': f'金额带小数，与字典「整数分」不符：{len(dec_rows)} 条',
                          'evidence': {'source_file': ORDER_FILE, 'sample_rows': dec_rows[:8]}})

    tag_nonstandard = []
    for r in members:
        raw = r['raw'].get('tag', '')
        if raw in MISSING:
            continue
        for tok in raw.replace('，', ',').replace('、', ',').split(','):
            if tok.strip() and tok.strip() not in LEGAL_TAGS:
                tag_nonstandard.append(r['source_row'])
                break
    if tag_nonstandard:
        anomalies.append({'pattern': f'tag 含字典外标签或备注文字：{len(tag_nonstandard)} 条会员记录',
                          'evidence': {'source_file': MEMBER_FILE, 'sample_rows': tag_nonstandard[:20]}})

    differences.append({'source_file': MEMBER_FILE, 'field': 'lv',
                        'dictionary_claim': '代码 1 普通，2 银卡，3 金卡',
                        'actual': '实际为中文文本 普通/银卡/金卡',
                        'impact': '等级映射须按中文取值，不能按数字代码解析'})
    stat_counts = Counter(r['raw']['stat'] for r in members)
    differences.append({'source_file': MEMBER_FILE, 'field': 'stat',
                        'dictionary_claim': '1 正常，2 冻结，3 注销',
                        'actual': f"实际取值 {sorted(stat_counts)}，含字典未定义的 0（{stat_counts.get('0', 0)} 条）",
                        'impact': '0 为未激活（老周访谈确认），映射 account_status=未激活，不能当正常或丢弃'})
    src_counts = Counter(r['raw']['src_ch'] for r in members)
    differences.append({'source_file': MEMBER_FILE, 'field': 'src_ch',
                        'dictionary_claim': '门店、小程序、商城',
                        'actual': f"实际多出「系统导入」（{src_counts.get('系统导入', 0)} 条）",
                        'impact': '注册渠道映射补系统导入，且该批记录 reg_dev 为空'})
    shop_codes = {r['raw']['shop_cd'] for r in shops}
    reg_shop_bad = [r['source_row'] for r in members if r['raw']['reg_shop'] not in shop_codes]
    differences.append({'source_file': MEMBER_FILE, 'field': 'reg_shop',
                        'dictionary_claim': '4 位数字，见门店表',
                        'actual': f'{len(reg_shop_bad)} 条会员的注册门店不在门店表（会员端 {len({r["raw"]["reg_shop"] for r in members})} 个编码 vs 门店表 {len(shop_codes)} 家）',
                        'impact': '2025 后新门店带字母前缀（老周访谈确认）；注册门店保留原编码，逐条核对待核'})
    differences.append({'source_file': ORDER_FILE, 'field': 'amt_total/amt_pay/amt_rfd',
                        'dictionary_claim': '整数，单位：分',
                        'actual': f'{len(dec_rows)} 条金额带小数点，示例 {orders[0]["raw"]["amt_total"]}，以元为单位',
                        'impact': '按 Decimal 乘 100 转整数分，避免金额缩小 100 倍（老周访谈确认）'})
    card_kinds = Counter(r['raw']['card_kind'] for r in cards)
    differences.append({'source_file': CARD_FILE, 'field': 'card_kind',
                        'dictionary_claim': '悦享卡（年）、家庭季卡、异业联名卡、体验卡',
                        'actual': f"实际含「悦享年卡」{card_kinds.get('悦享年卡', 0)} 条、「员工卡」{card_kinds.get('员工卡', 0)} 条，且「悦享卡（年）」{card_kinds.get('悦享卡（年）', 0)} 条",
                        'impact': '悦享年卡与悦享卡（年）为同一卡种别名、员工卡不计付费会员资格（陈姐访谈确认）'})
    differences.append({'source_file': MEMBER_FILE, 'field': 'tag',
                        'dictionary_claim': '多个标签用逗号分隔，取值见附录 12 项标签表',
                        'actual': f'{len(tag_nonstandard)} 条会员含字典外标签或整条备注（含触达限制、联系状态等）',
                        'impact': '16 项正式标签与备注分离、触达限制全识别（小林访谈确认）'})
    area_counts = Counter(r['raw']['area'] for r in shops)
    differences.append({'source_file': SHOP_FILE, 'field': 'area',
                        'dictionary_claim': '华东、华南、华北',
                        'actual': f"实际含 {sorted(area_counts)}，多出西南、华中",
                        'impact': '字典过时，大区映射直接保留西南、华中'})

    return {'contract_version': 'w04-0.1.0', 'data_version': context['data_version'],
            'fields': fields, 'anomalies': anomalies, 'dictionary_differences': differences}


def adapt(tables, rules, context):
    config = {r['rule_id']: r for r in rules['abnormal_records']}
    for setting in rules['invalid_values']:
        if setting['action'] != 'keep_raw':
            raise ValueError('INVALID_VALUE_ACTION_UNSUPPORTED')
    # Enforce that the rule file actually drives the key decisions.
    if config['orphan_order']['action'] != 'quarantine' or config['orphan_order']['reason_code'] != 'UNLINKED_ACCOUNT':
        raise ValueError('ORPHAN_RULE_UNSUPPORTED')
    if config['duplicate_row']['action'] != 'deduplicate':
        raise ValueError('DUPLICATE_RULE_UNSUPPORTED')
    if config['money_yuan']['action'] != 'normalize':
        raise ValueError('MONEY_RULE_UNSUPPORTED')

    tags_cfg = rules['tag_cleaning']
    known = {line.strip() for line in
             (Path(context['rules_dir']) / tags_cfg['legal_tags_source'])
             .read_text(encoding='utf-8').splitlines() if line.strip()}
    delimiters = tags_cfg['delimiters']

    result = {name: [] for name in
              ['members', 'orders', 'stores', 'cards', 'member_tags', 'member_notes', 'quarantine']}
    counts = {kind: {'read': len(tables.get(filename, {}).get('rows', [])),
                     'accepted': 0, 'quarantined': 0, 'deduplicated': 0}
              for kind, filename in FILES.items()}
    samples = []
    accepted_members, stores = set(), set()

    def isolate(kind, row, code):
        counts[kind]['quarantined'] += 1
        result['quarantine'].append({
            'record_type': kind, 'source_file': row['source_file'],
            'source_row': row['source_row'], 'reason_code': code,
            'raw_json': json.dumps(row['raw'], ensure_ascii=False, sort_keys=True)})
        if not any(s['status'] == 'quarantined' for s in samples):
            samples.append({'source_file': row['source_file'], 'source_row': row['source_row'],
                            'status': 'quarantined',
                            'destination': f'quarantine.csv 记录 {len(result["quarantine"])}',
                            'reason': code})

    for kind in ['shop', 'member', 'order', 'card']:
        filename = FILES[kind]
        rows = tables.get(filename, {}).get('rows', [])
        seen_identity, key_values = set(), defaultdict(set)
        for row in rows:
            key_values[row['raw'][KEYS[kind]]].add(tuple(row['raw'].items()))
        for row in rows:
            raw = row['raw']
            identity = tuple(raw.items())
            if identity in seen_identity:
                counts[kind]['deduplicated'] += 1
                continue
            seen_identity.add(identity)
            if len(key_values[raw[KEYS[kind]]]) > 1:
                isolate(kind, row, config['duplicate_row']['reason_code'])
                continue
            try:
                if kind == 'shop':
                    if raw['area'] not in ('华东', '华南', '华北', '西南', '华中'):
                        raise ValueError('INVALID_REGION')
                    mapped = {'store_id': raw['shop_cd'], 'region': raw['area'],
                              'store_name': raw['shop_nm']}
                    stores.add(raw['shop_cd'])
                elif kind == 'member':
                    if raw['stat'] not in STATUS_MAP:
                        raise ValueError('INVALID_ACCOUNT_STATUS')
                    if raw['src_ch'] not in REG_CHANNELS:
                        raise ValueError('INVALID_REGISTERED_CHANNEL')
                    mapped = {
                        'member_id': raw['hy_id'],
                        'registered_at': _date(raw['join_dt']),
                        'home_store_id': raw['reg_shop'],
                        'tier': raw['lv'],
                        'account_status': STATUS_MAP[raw['stat']],
                        'registered_channel': raw['src_ch'],
                        'created_at': _date(raw['create_tm']),
                    }
                    accepted_members.add(raw['hy_id'])
                    tag_raw = raw.get('tag', '')
                    if tag_raw not in MISSING:
                        tags, notes = _split_tag(tag_raw, delimiters, known)
                        emitted = set()
                        for tag in tags:
                            if tag not in emitted:
                                result['member_tags'].append({'member_id': raw['hy_id'], 'tag': tag})
                                emitted.add(tag)
                        for note in notes:
                            entry = {'member_id': raw['hy_id'], 'source_file': filename,
                                     'source_row': row['source_row'], 'source_field': 'tag',
                                     'raw_text': tag_raw, 'note_text': note,
                                     'category': _note_category(note)}
                            if entry not in result['member_notes']:
                                result['member_notes'].append(entry)
                elif kind == 'order':
                    if raw['hy_id'] not in accepted_members:
                        raise ValueError(config['orphan_order']['reason_code'])
                    if raw['ord_stat'] not in ORDER_STATUS:
                        raise ValueError('UNSUPPORTED_ORDER_STATUS')
                    if raw['ch'] not in CHANNELS:
                        raise ValueError('INVALID_ORDER_CHANNEL')
                    paid, refund = _cents(raw['amt_pay']), _cents(raw['amt_rfd'])
                    if refund > paid:
                        raise ValueError('REFUND_EXCEEDS_PAID')
                    mapped = {
                        'order_id': raw['ord_no'], 'member_id': raw['hy_id'],
                        'store_id': raw['shop_cd'], 'ordered_at': _date(raw['ord_tm']),
                        'status': ORDER_STATUS[raw['ord_stat']],
                        'gross_cents': _cents(raw['amt_total']),
                        'paid_cents': paid, 'refund_cents': refund,
                        'quantity': int(raw['qty']), 'channel': raw['ch'],
                    }
                else:
                    card_kind = CARD_ALIAS.get(raw['card_kind'], raw['card_kind'])
                    if card_kind == '员工卡':
                        raise ValueError(config['employee_card']['reason_code'])
                    if card_kind not in CARD_TYPES:
                        raise ValueError('UNSUPPORTED_CARD_TYPE')
                    if raw['hy_id'] not in accepted_members:
                        raise ValueError(config['orphan_order']['reason_code'])
                    ended = None if raw['stop_dt'] in MISSING else _date(raw['stop_dt'])
                    mapped = {
                        'card_id': raw['card_no'], 'member_id': raw['hy_id'],
                        'card_type': card_kind,
                        'valid_from': _date(raw['st_dt']),
                        'valid_until': _date(raw['ed_dt']),
                        'ended_at': ended,
                        'card_paid_cents': _cents(raw['pay_amt']),
                    }
            except (ValueError, InvalidOperation) as exc:
                isolate(kind, row, str(exc) if isinstance(exc, ValueError) else 'INVALID_MONEY')
                continue
            result[TABLES[kind]].append(mapped)
            counts[kind]['accepted'] += 1
            if kind == 'order' and not any(s['status'] == 'accepted' for s in samples):
                samples.append({'source_file': filename, 'source_row': row['source_row'],
                                'status': 'accepted',
                                'destination': f'orders.csv 记录 {len(result["orders"])}',
                                'reason': '字段、单位、日期和关联符合契约'})

    mapping = [
        {'source_file': MEMBER_FILE, 'source_fields': ['hy_id'], 'target': 'members.member_id', 'transformation': '保留会员号'},
        {'source_file': MEMBER_FILE, 'source_fields': ['join_dt'], 'target': 'members.registered_at', 'transformation': '多格式日期解析为 ISO 日期'},
        {'source_file': MEMBER_FILE, 'source_fields': ['reg_shop'], 'target': 'members.home_store_id', 'transformation': '保留原注册门店编码（2025 后含字母前缀）'},
        {'source_file': MEMBER_FILE, 'source_fields': ['lv'], 'target': 'members.tier', 'transformation': '按中文等级原值保留'},
        {'source_file': MEMBER_FILE, 'source_fields': ['stat'], 'target': 'members.account_status', 'transformation': '0 未激活、1 活跃、2 冻结、3 注销'},
        {'source_file': MEMBER_FILE, 'source_fields': ['src_ch'], 'target': 'members.registered_channel', 'transformation': '保留含系统导入的渠道取值'},
        {'source_file': MEMBER_FILE, 'source_fields': ['create_tm'], 'target': 'members.created_at', 'transformation': '取建档日期为 ISO 日期'},
        {'source_file': MEMBER_FILE, 'source_fields': ['tag'], 'target': 'member_tags.tag', 'transformation': '仅 16 项确认标签进入标签表'},
        {'source_file': MEMBER_FILE, 'source_fields': ['tag'], 'target': 'member_notes.raw_text', 'transformation': '完整原值保留，非标签文字按原顺序记为备注并识别触达限制'},
        {'source_file': ORDER_FILE, 'source_fields': ['ord_no', 'hy_id', 'shop_cd', 'ord_tm', 'ord_stat', 'amt_total', 'amt_pay', 'amt_rfd', 'qty', 'ch'], 'target': 'orders.*', 'transformation': '金额按元乘 100 转整数分；状态映射 paid/cancelled；孤儿与超额退款隔离、完全重复去重'},
        {'source_file': CARD_FILE, 'source_fields': ['card_no', 'hy_id', 'card_kind', 'st_dt', 'ed_dt', 'stop_dt', 'pay_amt'], 'target': 'cards.*', 'transformation': '悦享卡（年）别名归一为悦享年卡；员工卡隔离；金额元转分；日期 ISO 化'},
        {'source_file': SHOP_FILE, 'source_fields': ['shop_cd', 'shop_nm', 'area'], 'target': 'stores.*', 'transformation': '保留含西南、华中在内的大区取值'},
    ]
    coverage = {
        'source': '新 CRM 导出的会员、订单、会员卡、门店 4 个文件；门店老收银系统的一部分会员消费记录、旧 POS 未导出，小林回访/勿扰工作账仅作对照核验不导入查询库。',
        'time_range': {'start': '2024-09-01', 'end_exclusive': '2026-09-01'},
        'quarantined': {k: v['quarantined'] for k, v in counts.items()},
        'notes': '订单按页拉取存在页间重复；字典 v2.3 未同步 stat 0、src_ch 系统导入、金额元单位、新增标签与大区、卡种别名与员工卡（均经老周/小林/陈姐访谈核实）。',
    }
    return {'tables': result, 'record_counts': counts, 'field_mapping': mapping,
            'samples': samples, 'coverage_notes': coverage}


def reconcile(payload):
    meta = payload['metadata']
    manifest = payload['manifest']
    rows, all_balanced = [], True
    for kind, filename in FILES.items():
        values = dict(meta['record_counts'][kind])
        read = len(payload['source'][filename]['rows'])
        actual = payload['first']['counts']['raw_' + TABLES[kind]]
        balanced = (read == values['read'] ==
                    values['accepted'] + values['quarantined'] + values['deduplicated']
                    and actual == values['accepted'])
        all_balanced = all_balanced and balanced
        rows.append({'record_type': kind, **values,
                     'reconciliation': {
                         'balanced': balanced,
                         'evidence': f'源文件 {read} = 接受 {values["accepted"]} + 隔离 {values["quarantined"]} + 去重 {values["deduplicated"]}；库内 {actual}'}})
    clean = payload['cleaned']['orders.csv']['rows']
    total = sum(int(r['raw']['paid_cents']) for r in clean)
    before, after = payload['first']['counts'], payload['second']['counts']
    repeat = before == after
    good = (all_balanced and repeat
            and len(clean) == payload['first']['order_count'] == payload['second']['order_count']
            and total == payload['first']['paid_cents'] == payload['second']['paid_cents'])
    return {'contract_version': 'w04-0.1.0', 'data_version': manifest['id'],
            'field_mapping': meta['field_mapping'], 'record_counts': rows,
            'samples': meta['samples'],
            'repeat_import': {'first_run_id': payload['first_run_id'],
                              'second_run_id': payload['second_run_id'],
                              'before': before, 'after': after, 'row_counts_equal': repeat},
            'test_result': {
                'passed': good,
                'details': f'清洗后订单 {len(clean)} 条，实付 {total} 分；两次独立导入计数、金额逐项比对。'}}
