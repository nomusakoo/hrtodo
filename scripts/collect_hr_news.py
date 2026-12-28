#!/usr/bin/env python3
"""인사노무 공개 자료(법개정·판례·노동위 판정·행정해석·보도자료·해외)를 모아 data/hr-news.json 으로 저장.

- 표준 라이브러리만 사용. 공개된 목록 페이지/RSS의 제목·요지·날짜·링크만 저장하고 본문은 원문 링크로 연결.
- 출처 하나가 실패해도 나머지는 계속하고, 실패한 출처는 지난번 자료를 그대로 유지.
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data', 'hr-news.json')
KO = os.path.join(ROOT, 'data', 'hr-news-ko.json')  # 해외 자료 번역 {원문: 한국어}. 한 번 번역한 문장은 다시 요청하지 않음
KST = dt.timezone(dt.timedelta(hours=9))
UA = 'Mozilla/5.0 (compatible; hrtodo-news/1.0)'
KEEP_PER_SOURCE = 60
LAW = 'https://www.law.go.kr/LSW/'
MOEL = 'https://www.moel.go.kr'

# 주제 분류 (제목+요지에 단어가 있으면 태그). 한국어 / 영어 / 일본어
TOPICS = [
    ('임금', r'임금|수당|상여|성과급|최저임금|체불|\bwages?\b|\bpay gap\b|overtime|underpa|賃金'),
    ('근로시간', r'근로시간|노동시간|연장근로|주\s?52|교대|휴게|유연근|재택|포괄임금|working (time|hours)|flexible work|労働時間|働き方|テレワーク'),
    ('휴가·육아', r'연차|휴가|휴직|휴일|출산|육아|(?<!선)임신|모성|가족돌봄|parental|maternity|paternity|family leave|medical leave|pregnan|sick (pay|leave)|育児|介護休業|休暇'),
    ('해고·징계', r'해고|징계|정직(?!업)|감봉|면직|(?<!안)전보(?!건)|전직|배치전환|대기발령|갱신기대|갱신거절|구제신청|dismissal|terminat|\bfir(ed|ing)\b|redundanc|解雇|懲戒'),
    ('노사관계', r'노동조합|노조|단체교섭|단체협약|교섭|쟁의|파업|부당노동행위|노사|조합원|노란봉투|\bunions?\b|collective bargaining|\bstrikes?\b|social dialogue|労働組合|労使|春闘'),
    ('산재·안전', r'산업안전|산업재해|산재|중대재해|업무상\s?재해|안전보건|요양급여불승인|장해|occupational safety|workplace (safety|injur)|health and safety|労働災害|労災|安全衛生'),
    ('퇴직·연금', r'퇴직|정년|고령자|계속고용|retirement|pension|ERISA|定年|高年齢'),
    ('차별·괴롭힘', r'차별|괴롭힘|성희롱|남녀고용|고용평등|discriminat|harass|retaliat|equal (pay|employment)|disabilit|ハラスメント|男女雇用|女性活躍'),
    ('채용·고용형태', r'채용|기간제|비정규|단시간|파견|도급|사내하[도청]|근로자성|근로자로 인정|근로자에 해당|직업안정|외국인\s?(근로자|노동자|고용)|고용보험|실업급여|고용률|고용동향|hiring|recruit|contractor|temporary (agency|work|nonagri)|foreign (worker|national)|minimum age|platform work|employment (rights|status|law|contract)|雇用|派遣|有期|外国人労働'),
]
TOPIC_RE = [(n, re.compile(p, re.I)) for n, p in TOPICS]


def topics(text):
    return [n for n, r in TOPIC_RE if r.search(text)]


def fetch(url, data=None, encoding='utf-8'):
    body = urllib.parse.urlencode(data).encode() if data else None
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, data=body, headers={'User-Agent': UA, 'Accept-Language': 'ko,en;q=0.8'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode(encoding, 'replace')
        except Exception as e:  # 네트워크 오류는 한 번만 재시도
            last = e
            time.sleep(1.5)
    raise last


def clean(s):
    s = re.sub(r'</?strong[^>]*>', '', html.unescape(s or ''))  # 검색어 강조 표시는 띄어쓰기 없이 제거
    s = re.sub(r'<[^>]+>', ' ', s)
    return re.sub(r'\s+', ' ', html.unescape(s)).strip()


def norm_date(s):
    s = (s or '').strip()
    m = re.search(r'(\d{4})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})', s)
    if m:
        return '%04d-%02d-%02d' % tuple(map(int, m.groups()))
    return parsedate_to_datetime(s).strftime('%Y-%m-%d')


def item(id_, title, date, url, summary='', ref='', badge='', country='KR'):
    title = clean(title)
    summary = clean(summary)
    if summary == title:
        summary = ''
    if len(summary) > 300:
        summary = summary[:300].rstrip() + '…'
    return dict(id=id_, title=title, date=norm_date(date), url=url, summary=summary, ref=clean(ref),
                badge=badge, country=country, topics=topics(title + ' ' + summary))


def rows(page):
    return re.findall(r'<tr\b.*?</tr>', page, re.S)


def feed(url):
    """RSS / RDF / Atom 공통 파서 → (title, link, date, summary)"""
    root = ET.fromstring(fetch(url).lstrip('\ufeff \r\n\t'))
    out = []
    for el in root.iter():
        if el.tag.split('}')[-1] not in ('item', 'entry'):
            continue
        d = {}
        for c in el:
            k = c.tag.split('}')[-1]
            v = c.get('href') if k == 'link' and c.get('href') else ''.join(c.itertext())
            d.setdefault(k, v)
        date = d.get('pubDate') or d.get('date') or d.get('updated') or ''
        if d.get('title') and d.get('link') and date:
            out.append((d['title'], d['link'].strip(), date, d.get('description') or d.get('summary') or ''))
    if not out:
        raise RuntimeError('피드에 자료가 없음')
    return out


# ── 국내 ─────────────────────────────────────────────

def moel_board(path, view, key, idp, badge='', need_topic=False, drop=None, pages=1):
    out, seen = [], 0
    all_rows = [r for p in range(1, pages + 1) for r in rows(fetch('%s%s?pageIndex=%d' % (MOEL, path, p)))]
    for r in all_rows:
        a = re.search(r'href="[^"]*?%s=(\d+)"[^>]*>(.*?)</a>' % key, r, re.S)
        d = re.search(r'aria-label="(?:등록일|게시일)">\s*([\d.]+)', r)
        if not a or not d:
            continue
        seen += 1
        title = clean(a.group(2))
        b = badge
        m = re.match(r'\[([^\]]{1,8})\]\s*(.+)', title)
        if m and not badge:
            b, title = m.group(1), m.group(2)
        it = item(idp + a.group(1), title, d.group(1), '%s%s?%s=%s' % (MOEL, view, key, a.group(1)), badge=b)
        if (drop and re.search(drop, title)) or (need_topic and not it['topics']):
            continue
        out.append(it)
    if not seen:
        raise RuntimeError('목록을 읽지 못함 (페이지 구조가 바뀌었을 수 있음)')
    return out


def src_revision():
    return moel_board('/info/lawinfo/revision/list.do', '/info/lawinfo/revision/view.do', 'bbs_seq', 'rev', drop='직제', pages=3)


def src_rule():
    return moel_board('/info/lawinfo/instruction/list.do', '/info/lawinfo/instruction/view.do', 'bbs_seq', 'rule', need_topic=True, pages=5)


def src_lawmaking():
    return [item('mk' + re.search(r'(\d+)$', l).group(1), t, d, l, badge='행정예고' if '행정예고' in t else '입법예고')
            for t, l, d, _ in feed(MOEL + '/rss/lawinfo.do') if '직제' not in t]


def src_moel_news():
    return moel_board('/news/enews/report/enewsList.do', '/news/enews/report/enewsView.do', 'news_seq', 'news', need_topic=True, badge='보도자료', pages=5)


PREC_QUERIES = ['근로기준법', '노동조합 및 노동관계조정법', '근로자퇴직급여 보장법', '산업재해보상보험법', '남녀고용평등', '기간제 및 단시간근로자', '파견근로자보호']


def src_precedent():
    found = {}
    for q in PREC_QUERIES:
        page = fetch(LAW + 'precSc.do?' + urllib.parse.urlencode(dict(
            menuId=7, subMenuId=47, tabMenuId=213, outmax=15, pg=1, section='bdyText', selSort1=2, selSort2='DESC', query=q)))
        parts = {}
        for seq, body in re.findall(r'onclick="precView\(\'(\d+)\'[^"]*"[^>]*>(.*?)</a>', page, re.S):
            parts.setdefault(seq, []).append(body)
        for seq, bodies in parts.items():
            m = re.search(r'<span>\s*\[(.+?)\]\s*</span>', bodies[0], re.S)
            if not m:
                continue
            ref = clean(m.group(1))
            name = clean(bodies[0].replace(m.group(0), ''))
            holding = clean(bodies[1]) if len(bodies) > 1 else ''
            it = item('prec' + seq, name, ref, LAW + 'precInfoP.do?precSeq=' + seq, holding.replace('...', '…'), ref,
                      '대법원' if ref.startswith('대법원') else '하급심')
            if topics(holding or name):  # 판시사항이 노동 쟁점인 것만 (죄명에만 근로기준법이 섞인 사건 제외)
                found[seq] = it
        time.sleep(0.4)
    return list(found.values())


def src_nlrc():
    page = fetch('https://nlrc.go.kr/nlrc/mainCase/mainJudgment/list.do', dict(
        jgmtDcsnSeCd=65, dataSeCd='', pageIndex=1, recordCountPerPage=30, likeColumn='TTL_NM', likeCondition=''))
    out = []
    for r in rows(page):
        a = re.search(r'data-jgmt-sn="(\d+)"[^>]*>(.*?)</a>', r, re.S)
        d = re.search(r'(\d{4}-\d{2}-\d{2})', r)
        k = re.search(r'pc_blue">(.*?)</span>', r, re.S)
        if a and d:
            out.append(item('nlrc' + a.group(1), a.group(2), d.group(1),
                            'https://nlrc.go.kr/nlrc/mainCase/judgment/detail.do?jgmtSn=%s&jgmtDcsnSeCd=65' % a.group(1),
                            badge=clean(k.group(1)) if k else ''))
    return out


def src_interpretation():
    page = fetch(LAW + 'cgmExpcSc.do?' + urllib.parse.urlencode(dict(
        menuId=11, subMenuId=817, tabMenuId=829, outmax=90, pg=1, ofiCls1='부', ofiCls2=350101, selSort1=2, selSort2='DESC')))
    parts = {}
    for seq, org, body in re.findall(r'onclick="cgmExpcView\(\'(\d+)\',\s*\'(\d+)\'[^"]*"[^>]*>(.*?)</a>', page, re.S):
        parts.setdefault((seq, org), []).append(body)
    out = []
    for (seq, org), bodies in parts.items():
        m = re.search(r'<span>\s*\[(.+?)\]\s*</span>', bodies[0], re.S)
        if not m:
            continue
        it = item('exp' + seq, bodies[0].replace(m.group(0), ''), m.group(1),
                  LAW + 'cgmExpcInfoP.do?cgmExpcDatSeq=%s&ofiClsCd=%s' % (seq, org),
                  bodies[1] if len(bodies) > 1 else '', badge='고용노동부')
        if it['topics']:
            out.append(it)
    return out


# 저작권 점검(2026-12-28). 출처를 더할 때는 이용약관·RSS 조건을 먼저 확인할 것
# - 법령·고시·훈령·판결·노동위 판정: 저작권법 제7조(보호받지 못하는 저작물). 법령정보센터는 자유이용 안내
# - 고용노동부 게시물: 공공누리 표시가 없으면 사전 협의 대상이라 제목과 링크만
# - 영국 OGL v3.0, EU CC BY 4.0(출처·번역 표시), 미국 연방관보 1 CFR 2.6(재배포 제한 없음)
# - 미국 EEOC: 별도 이용 조건을 찾지 못해 제목과 링크만
# - 제외: 언론사 RSS(개인 구독만 허용), 일본 후생노동성 RSS(재배포·홈페이지 작성 거절)
# ── 해외 ─────────────────────────────────────────────

def world(url, idp, country, badge, title_only=False):
    out = []
    for t, l, d, s in feed(url):
        if not l.startswith('https://'):
            continue
        it = item(idp + re.sub(r'^https://[^/]+/', '', l)[-120:], t, d, l, s, badge=badge, country=country)
        if title_only:  # 주제 분류에만 쓰고 요약은 저장하지 않음
            it['summary'] = ''
        if it['topics']:
            out.append(it)
    return out


def src_us_eeoc():
    return world('https://www.eeoc.gov/rss.xml', 'eeoc:', 'US', 'EEOC', title_only=True)


def src_us_rules():
    return world('https://www.federalregister.gov/api/v1/documents.rss?conditions%5Bagencies%5D%5B%5D=labor-department'
                 '&conditions%5Btype%5D%5B%5D=RULE&conditions%5Btype%5D%5B%5D=PRORULE', 'fr:', 'US', '연방규정')


def src_uk():
    return world('https://www.gov.uk/search/news-and-communications.atom?organisations%5B%5D=department-for-business-and-trade'
                 '&keywords=employment+rights', 'uk:', 'UK', 'GOV.UK')


def src_eu():
    return world('https://employment-social-affairs.ec.europa.eu/node/2/rss_en', 'eu:', 'EU', 'EU 집행위')


SOURCES = [
    # key, 분류, 표시 이름, 목록 주소, 함수
    ('revision', 'law', '고용노동부 제·개정 법령', MOEL + '/info/lawinfo/revision/list.do', src_revision),
    ('lawmaking', 'law', '고용노동부 입법·행정예고', MOEL + '/info/lawinfo/lawmaking/list.do', src_lawmaking),
    ('rule', 'law', '고용노동부 훈령·예규·고시', MOEL + '/info/lawinfo/instruction/list.do', src_rule),
    ('precedent', 'case', '국가법령정보센터 판례', LAW + 'precSc.do?menuId=7&subMenuId=47&tabMenuId=213', src_precedent),
    ('nlrc', 'nlrc', '중앙노동위원회 주요판정', 'https://nlrc.go.kr/nlrc/mainCase/judgment/index.do', src_nlrc),
    ('interpretation', 'interp', '국가법령정보센터 부처 해석', LAW + 'cgmExpcSc.do?menuId=11&subMenuId=817&tabMenuId=829', src_interpretation),
    ('moelnews', 'news', '고용노동부 보도자료', MOEL + '/news/enews/report/enewsList.do', src_moel_news),
    ('us_eeoc', 'world', '미국 EEOC', 'https://www.eeoc.gov/newsroom', src_us_eeoc),
    ('us_rules', 'world', '미국 연방관보(노동부)', 'https://www.federalregister.gov/agencies/labor-department', src_us_rules),
    ('uk', 'world', '영국 기업통상부', 'https://www.gov.uk/search/news-and-communications', src_uk),
    ('eu', 'world', 'EU 고용총국', 'https://employment-social-affairs.ec.europa.eu/news_en', src_eu),
]


# ── 해외 자료 한국어 번역 ─────────────────────────────

class QuotaExceeded(Exception):
    pass


def translate(text, lang):
    """무료 공개 번역 API(MyMemory, 하루 약 5,000자). 공개 자료의 제목·요약만 보냄."""
    q = text.encode()[:490].decode('utf-8', 'ignore')  # 요청 한 번에 500바이트까지
    try:
        d = json.loads(fetch('https://api.mymemory.translated.net/get?' + urllib.parse.urlencode({'q': q, 'langpair': lang + '|ko'})))
    except urllib.error.HTTPError as e:
        raise QuotaExceeded() if e.code == 429 else e
    ko = clean((d.get('responseData') or {}).get('translatedText') or '')
    if str(d.get('responseStatus')) == '429' or 'MYMEMORY WARNING' in ko.upper():
        raise QuotaExceeded()
    return ko if str(d.get('responseStatus')) == '200' and re.search('[가-힣]', ko) else ''


def polish(text, ko):
    """자주 나오는 오역 바로잡기 (저장된 번역에도 매번 적용)."""
    # 'A to Pay $N in ... Lawsuit'는 대부분 합의·동의명령인데 '판결'로 번역됨
    if re.search(r'\bto pay\b', text, re.I) and not re.search(r'jury|verdict|judge?ment|court|ruling', text, re.I):
        ko = re.sub(r'(?:배상|지급|지불)\s?판결', '지급', ko)
    ko = re.sub(r'미국 (?:연방 )?고용[가-힣 ]{2,12}위원회(?=\(EEOC)', '미국 고용평등기회위원회', ko)
    return ko.replace('후생노동부', '후생노동성')


def add_korean(items):
    try:
        with open(KO, encoding='utf-8') as f:
            memo = json.load(f)
    except (OSError, ValueError):
        memo = {}
    foreign = [i for i in items if i['country'] != 'KR']
    # 제목을 모두 끝낸 뒤 요약 — 하루 한도를 넘으면 남은 것은 다음 날 이어서
    todo = [(i[k], 'en') for k in ('title', 'summary') for i in foreign if i[k]]
    pending = [t for t in dict.fromkeys(todo) if t[0] not in memo]
    deadline = time.monotonic() + 60  # 번역이 느려도 수집 전체가 늦어지지 않게
    new, stop = 0, ''
    with ThreadPoolExecutor(max_workers=4) as ex:
        for n in range(0, len(pending), 4):
            if stop or time.monotonic() > deadline:
                stop = stop or '시간 초과'
                break
            chunk = pending[n:n + 4]
            for (text, _), job in zip(chunk, [ex.submit(translate, *t) for t in chunk]):
                try:
                    ko = job.result()
                    if ko:
                        memo[text] = ko
                        new += 1
                except QuotaExceeded:
                    stop = '하루 한도 도달'
                except Exception as e:
                    stop = '오류 ' + type(e).__name__
    if stop:
        print('번역 중단(%s) — 나머지는 다음 실행 때 이어서 번역' % stop)
    for i in foreign:
        for k in ('title', 'summary'):
            i.pop(k + 'Ko', None)
            if memo.get(i[k]):
                i[k + 'Ko'] = polish(i[k], memo[i[k]])
    used = {t for t, _ in todo}
    with open(KO, 'w', encoding='utf-8') as f:
        json.dump({t: k for t, k in memo.items() if t in used}, f, ensure_ascii=False, indent=0, sort_keys=True)
        f.write('\n')
    print('해외 번역: 새로 %d / 제목 %d/%d건 완료' % (new, sum('titleKo' in i for i in foreign), len(foreign)))


def run(source):
    key, cat, name, home, fn = source
    try:
        items = fn()
        if not items and key in ('precedent', 'nlrc', 'interpretation'):
            raise RuntimeError('자료 0건 (페이지 구조가 바뀌었을 수 있음)')
        for it in items:
            it.update(cat=cat, src=key)
        return key, items, None
    except Exception as e:
        return key, [], '%s: %s' % (type(e).__name__, str(e)[:150])


def main():
    try:
        with open(OUT, encoding='utf-8') as f:
            prev = json.load(f)
    except (OSError, ValueError):
        prev = {'items': [], 'sources': []}
    prev_src = {s['key']: s for s in prev.get('sources', [])}
    today = dt.datetime.now(KST).strftime('%Y-%m-%d')

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(run, SOURCES))

    items, sources, failed = [], [], []
    for (key, cat, name, home, _), (_, got, err) in zip(SOURCES, results):
        merged = {i['id']: i for i in prev.get('items', []) if i.get('src') == key}
        merged.update({i['id']: i for i in got})
        kept = sorted(merged.values(), key=lambda i: (i['date'], i['id']), reverse=True)[:KEEP_PER_SOURCE]
        items += kept
        sources.append(dict(key=key, cat=cat, name=name, url=home, ok=not err,
                            lastOk=today if not err else prev_src.get(key, {}).get('lastOk', '')))
        if err:
            failed.append(key)
            print('::warning::%s 수집 실패 — %s' % (name, err))
        print('%-15s 새로 받음 %3d / 보관 %3d %s' % (key, len(got), len(kept), '실패' if err else ''))

    if len(failed) == len(SOURCES):
        print('::error::모든 출처 수집 실패 — 기존 파일을 유지합니다.')
        return 1
    items.sort(key=lambda i: (i['date'], i['id']), reverse=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    add_korean(items)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(dict(updatedAt=dt.datetime.now(KST).isoformat(timespec='minutes'), sources=sources, items=items),
                  f, ensure_ascii=False, indent=0)
        f.write('\n')
    print('총 %d건 저장' % len(items))
    return 0


if __name__ == '__main__':
    sys.exit(main())
