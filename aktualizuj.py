"""ŠKST Michalovce 2026/27. Obnova z verejných stránok, iba štandardná knižnica Pythonu."""
import argparse, datetime as dt, json, os, re, sys, tempfile, time
from html.parser import HTMLParser
from pathlib import Path
from urllib import request, parse, robotparser, error
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent
START, END = '/*SKST-START*/', '/*SKST-END*/'
TEAMS = ['ŠKST Michalovce', 'ŠKST Michalovce B', 'ŠKST Michalovce C',
         'ŠKST Michalovce D', 'TJ Čečehov', 'TJ Čečehov B']
LEAGUE = [0,1,2,3,1,2]
HOST = 'www.stolnytenis.info'
UA = 'SKST-Michalovce/1.0'
DATE = r'(\d{1,2})\.\s*(\d{1,2})\.\s*(20\d\d)\s+(\d{1,2}):(\d\d)'
ROUND = r'\b(\d+)\.\s*kolo\b'
COLS = ('pos','team__title','all','wins','draws','losts','score','points')

def check(test, why):
    if not test:
        raise ValueError(why)

def clean(value):
    return ' '.join(value.split())

def number(s):
    check(re.fullmatch(r'\d{1,4}',s), 'Neplatné číslo')
    return int(s)

def record(raw):
    pos,team,z,v,d,p,s,b=raw
    score=re.sub(r'\s+','',s)
    check(re.fullmatch(r'\d{1,4}:\d{1,4}',score),'Chýba skóre')
    check(0<len(team)<110 and not re.search(r'[<>{}]',team),'Chybný názov')
    return [team,number(z),number(v),number(p),score,number(b),number(pos.rstrip('.')),number(d)]

class Portal(HTMLParser):
    """Len text viditeľných polí na kartách tabuľky a zápasu."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[]
        self.rows=[]
        self.matches=[]
        self.round=None
        self.when=''
        self.table_rounds=[]
        self.headings=[]

    def handle_starttag(self,tag,attrs):
        if tag in ('area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'):
            return
        classes=set(dict(attrs).get('class','').split())
        self.stack.append((tag,classes,[],{}))

    def handle_data(self,data):
        if not self.stack or self.stack[-1][0] in ('script','style','noscript'):
            return
        if data.strip():
            self.stack[-1][2].append(data)

    def handle_endtag(self,tag):
        if not self.stack:
            return
        if self.stack[-1][0]!=tag:
            j=next((k for k in range(len(self.stack)-1,-1,-1) if self.stack[k][0]==tag),None)
            if j is None: return
            del self.stack[j+1:]
        tag,classes,parts,fields=self.stack.pop()
        text=clean(' '.join(parts))
        if tag in ('script','style','noscript'): return
        if tag in ('h2','h3') and text: self.headings.append(text)
        m=re.fullmatch(r'po (\d+)\.\s*kole',text,re.I)
        if m and tag!='option': self.table_rounds.append(int(m[1]))
        # Záhlavie má rovnakú triedu, ale chýba mu číselné poradie.
        if 'card__table__body' in classes and re.fullmatch(r'\d+\.?', fields.get('card__table__pos','')):
            item=record([fields['card__table__'+key] for key in COLS])
            self.rows.append(item)
        if 'mtchrnd' in classes:
            match=re.search(ROUND,text,re.I)
            self.round=int(match[1]) if match else None
            self.when=''
        elif 'mtchr__more' in classes:
            self.when=text
        elif 'mtchr' in classes and 'mtchr__home' in fields:
            stamp=self.when+' '+text
            found=re.search(DATE,stamp)
            check(found and self.round,'Neúplný termín alebo kolo')
            day,mon,year,hh,mm=map(int,found.groups())
            when=dt.datetime(year,mon,day,hh,mm)
            home,away=(fields['mtchr__'+t] for t in ('home','away'))
            score=''
            if re.search(r'\bKonečný\b',stamp,re.I):
                h,a=[number(fields['mtchr__'+t+'__score'].strip()) for t in ('home','away')]
                check(h+a>0 and max(h,a)<=30,'Nejasné konečné skóre')
                score=f'{h}:{a}'
            self.matches.append([when.date().isoformat(),when.strftime('%H:%M'),home,away,score,self.round])
            self.when=''
        if self.stack:
            parent=self.stack[-1]
            if text: parent[2].append(text)
            if not classes.intersection({'card__table__body','mtchr'}):
                parent[3].update(fields)
            for key in classes:
                if key.startswith(('card__table__','mtchr__')) and text:
                    parent[3][key]=text

def read_data(content):
    check(content.count(START)==1 and content.count(END)==1,'Nesprávna verzia stránky')
    return json.loads(content.split(START,1)[1].split(END,1)[0])

def inject(content,data):
    value=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c').replace('>',r'\u003e')
    return content.split(START,1)[0]+START+value+END+content.split(END,1)[1]

def urls(data):
    tables=data['tableUrls']
    items=tables+[tables[LEAGUE[k]].replace('/tabulka','/rozpis-muzstva?club_id='+str(n))
                  for k,n in enumerate(data['sources']['teams'])]
    check(len(items)==10 and all(re.fullmatch(r'https://www\.stolnytenis\.info/liga/sezona-2026-27-[\w-]+/(?:tabulka|rozpis-muzstva\?club_id=\d+)',u) for u in items),'Nečakaná adresa súťaže')
    return items

def read_url(url):
    class SameSite(request.HTTPRedirectHandler):
        def redirect_request(self,req,fp,code,msg,headers,newurl):
            check(parse.urlsplit(newurl)[:2]==('https',HOST),'Presmerovanie mimo výsledkový portál')
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    req=request.Request(url,headers={'User-Agent':UA,'Accept-Language':'sk'})
    with request.build_opener(SameSite()).open(req,timeout=25) as response:
        body=response.read(5_000_001)
        check(len(body)<=5_000_000 and response.status==200,'Neplatná odpoveď')
        return body.decode(response.headers.get_content_charset() or 'utf-8')

def fetch(data):
    robots=robotparser.RobotFileParser()
    try: robots.parse(read_url('https://'+HOST+'/robots.txt').splitlines())
    except error.HTTPError as ex:
        if ex.code!=404: raise
        robots.parse([])
    pages=[]
    for url in urls(data):
        check(robots.can_fetch(UA,url),'Portál túto automatickú kontrolu nepovoľuje')
        time.sleep(max(1,robots.crawl_delay(UA) or 0))
        page=Portal()
        page.feed(read_url(url))
        page.close()
        print('Zdroj', len(pages)+1, '– družstvá:',len(page.rows),'zápasy:',len(page.matches))
        pages.append(page)
    return pages

def game_key(g):
    return g[2],g[3],g[5]

def check_group(rows,old,start):
    check(len(rows)==len(old) and {r[0] for r in rows}=={r[0] for r in old},'Zmenený počet alebo názvy tímov')
    before={r[0]:r[1] for r in old}
    for i,r in enumerate(rows):
        check(r[6] in (i+1,start+i),'Nesprávne poradie družstiev')
        r[6]=start+i
        check(before[r[0]]<=r[1]<=60 and r[2]+r[3]+r[7]<=r[1],'Neúplné alebo zastarané poradie')
    return rows

def merge(old,pages,today):
    check(len(pages)==10,'Chýbajú zdroje')
    tables=old['standings']
    data=json.loads(json.dumps(old))
    first=pages[0].rows
    check(len(first)==24,'Chýba časť extraligy')
    data['standings'][0]=check_group(first[:6],tables[0][:6],1)+check_group(first[6:12],tables[0][6:],7)
    data['extraZaklad']=check_group(first[12:],old['extraZaklad'],1)
    for i in [1,2,3]:
        data['standings'][i]=check_group(pages[i].rows,tables[i],1)
    last_round=[0]*4
    old_games={game_key(g):g for g in old['games']}
    new={}
    members=[{r[0] for r in t} for t in tables]
    for i,page in enumerate(pages[4:]):
        club=TEAMS[i]
        liga=LEAGUE[i]
        seen=set()
        for g in page.matches:
            check(club in g[2:4] and g[2]!=g[3] and set(g[2:4])<=members[liga],'Iné mužstvo alebo súťaž')
            check('2026-07-01'<=g[0]<='2027-07-31' and 0<g[5]<50,'Termín mimo sezóny')
            key=game_key(g)
            check(key not in seen,'Duplicitný zápas v rozpise tímu')
            seen.add(key)
            prior=old_games.get(key)
            if g[4]:
                check(g[0]<=today,'Konečný výsledok v budúcnosti')
                last_round[liga]=max(last_round[liga],g[5])
            elif prior:
                check(not prior[4],'Portál prišiel o potvrdený výsledok')
                if len(prior)>6 and g[:2]!=prior[:2]:
                    g=prior.copy()
            check(key not in new or new[key]==g,'Rozpisy spoločného zápasu sa líšia')
            new[key]=g
        check(seen and all(k in seen for k,g in old_games.items() if club in g[2:4]),'Neúplný rozpis pre '+club)
        played=next(row[1] for row in data['standings'][liga] if row[0]==club)
        check(played==sum(bool(new[key][4]) for key in seen),'Výsledky a tabuľka sa nezhodujú pre '+club)
    data['games']=sorted(new.values(),key=lambda g:(g[0],g[1],g[2],g[3]))
    for i in range(4):
        r=max(pages[i].table_rounds or [last_round[i]])
        check(0<=r<=50,'Neplatné kolo')
        data['rounds'][i]=max(old['rounds'][i],r)
    check(today>=old['date'],'Dátum kontroly je starší ako uložená verzia')
    data['date']=today
    return data

def save(path,content):
    if path.read_text(encoding='utf-8')==content:return
    with tempfile.NamedTemporaryFile('w',dir=path.parent,encoding='utf-8',newline='\n',delete=False) as tmp:
        tmp.write(content)
    os.replace(tmp.name,path)

def main():
    parser=argparse.ArgumentParser(description='Kontrola tabuliek a zápasov ŠKST a TJ Čečehov')
    parser.add_argument('--html',type=Path,help='Voliteľná samostatná HTML verzia')
    parser.add_argument('--check',action='store_true',help='Kontrola bez zápisu')
    args=parser.parse_args()
    file=ROOT/'zapasy.js'
    content=file.read_text(encoding='utf-8')
    data=read_data(content)
    try: today=dt.datetime.now(ZoneInfo('Europe/Bratislava')).date()
    except ZoneInfoNotFoundError: today=dt.date.today()
    check(dt.date(2026,7,1)<=today<=dt.date(2027,7,31),'Skontrolujte nastavenie sezóny 2026/27')
    updated=merge(data,fetch(data),today.isoformat())
    if args.html:
        html=args.html.read_text(encoding='utf-8')
        check(read_data(html)==data,'Samostatná stránka je z inej verzie')
    if not args.check:
        save(file,inject(content,updated))
        if args.html:save(args.html,inject(html,updated))
    print('OK:',len(updated['games']),'zápasov,',sum(bool(g[4]) for g in updated['games']),'výsledkov, 4 súťaže.')
if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('Aktualizácia sa nedokončila:',exc,file=sys.stderr)
        sys.exit(1)
