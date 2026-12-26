"""Build numeric Excel tables with native formulas and saved formula results."""
import sys
from pathlib import Path
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base/'tools'))
import xlsxwriter as xw
from xlsxwriter.utility import xl_col_to_name as col
from report import read,V,SIZES
td=Path(sys.argv[1]) if len(sys.argv)>1 else base/'tables'
H=read(td,'summary.csv')
R=read(td,'refill.csv')
S=read(td,'stages.csv')
idx={(r['version'],r['n']):r for r in H}
vs=[v for v in V if (v,1) in idx]
book=xw.Workbook(str(td/'Lighthouse-B3-cache.xlsx'))
book.set_properties({'title':'Lighthouse 다건 서명 · 하위 트리 캐시 전후 비교','author':'leanXMSS M2 experiment'})
navy='#102C46';cpu='#31569A';gpu='#076D64';purple='#62448C';gray='#496477';pale='#E9F2F6';ink='#19364C'
def fmt(**kw):
    p=dict(font_name='맑은 고딕',font_size=10,font_color=ink,valign='vcenter')
    p.update(kw)
    return book.add_format(p)
title=fmt(bg_color=navy,bold=True,font_size=15,font_color='white',indent=1)
note=fmt(bg_color=pale,indent=1,font_color=gray)
sub=fmt(bg_color='#F2F6FA',indent=1,font_color=gray,font_size=10)
tip=fmt(bg_color='#E1F5EF',indent=1,font_color=gpu,bold=True)
neg=fmt(bg_color='#FFECE5',font_color='#A53C17')
low=fmt(bg_color='#FFF2D5',font_color='#905B05')
band={v:fmt(bg_color=v,bold=True,font_color='white',align='center') for v in [cpu,gpu,navy,purple,gray]}
types={'ms':'#,##0.000','pct':'0.00%;[Red]-0.00%;0.00%','x':'0.00"×"','int':'0','f':'0.00','label':'General'}
cache={}
def cell(ty,style,alt):
    key=(ty,style,alt)
    if key not in cache:
        bg=('#FFFFFF','#F3F7FA')[alt]
        if style==cpu: bg=('#F0F5FF','#E7F0FC')[alt]
        if style==gpu: bg=('#EBF8F4','#DFF3ED')[alt]
        if style==purple:bg=('#F6F1FC','#EDE7F9')[alt]
        cache[key]=fmt(num_format=types[ty],bg_color=bg,font_color=style or ink,
            bold=bool(style),align='center' if ty=='label' else 'right',indent=0 if ty=='label' else 1)
    return cache[key]
def text(s,r,left,right,value,sty,height):
    s.merge_range(r,left,r,right,value,sty);s.set_row(r,height)
def sheet(name,color,w):
    s=book.add_worksheet(name);s.hide_gridlines(2);s.set_zoom(90);s.set_tab_color(color)
    s.set_landscape();s.fit_to_pages(1,0);s.repeat_rows(0,4)
    s.set_margins(0.28,0.28,0.42,0.42)
    s.set_footer('&LleanXMSS   /   Lighthouse   /   M2&R&P / &N')
    for j,width in enumerate(w):s.set_column(j,j,width)
    return s
widths=[10,10,10,15,15,13,12,15,15,13,12,14,14]
cols=['버전','건수','세트','CPU 전','CPU 후','단축률','자체 배수','GPU 전','GPU 후','단축률','자체 배수','적용 전','적용 후']
data=[('version','label'),('n','int'),('sets','int'),('cpu_ms','ms'),('cpu_cache_ms','ms'),('cpu_saved_pct','pct'),('cpu_cache_x','x'),('gpu_ms','ms'),('gpu_cache_ms','ms'),('gpu_saved_pct','pct'),('gpu_cache_x','x'),('speedup_off','x'),('speedup_on','x')]
forms={5:'=1-E{r}/D{r}',6:'=D{r}/E{r}',9:'=1-I{r}/H{r}',10:'=H{r}/I{r}',11:'=D{r}/H{r}',12:'=E{r}/I{r}'}
def matrix(s,heading,desc,items,extra=True):
    text(s,0,0,12,heading,title,34)
    text(s,1,0,12,desc,note,24)
    text(s,2,0,12,'시간 단위는 ms이며 마지막 서명까지의 중앙값이다. 단축률은 양수일수록 개선 폭이 크다. CPU/GPU가 1배를 넘으면 GPU가 빠르다.',sub,23)
    groups=[(0,2,'측정 조건',gray),(3,6,'CPU  ·  캐시 전후',cpu),(7,10,'Metal B3  ·  캐시 전후',gpu),(11,12,'CPU / GPU',purple)]
    for a,b,name,c in groups:text(s,3,a,b,name,band[c],23)
    for i,name in enumerate(cols):
        sty=next(c for a,b,_,c in groups if a<=i<=b)
        s.write(4,i,name,band[sty])
    s.set_row(4,24)
    for j,r in enumerate(items,5):
        s.set_row(j,20)
        for k,(name,ty) in enumerate(data):
            val=r[name]
            if ty=='pct':val/=100
            style=cpu if k in (4,5) else gpu if k in (8,9) else purple if k==12 else None
            f=cell(ty,style,j%2)
            if k in forms:s.write_formula(j,k,forms[k].format(r=j+1),f,val)
            else:s.write(j,k,val,f)
    s.freeze_panes(5,3);end=len(items)+4
    if extra:s.autofilter(4,0,end,12)
    for c in [5,9]:s.conditional_format(5,c,end,c,{'type':'cell','criteria':'<','value':0,'format':neg})
    s.conditional_format(5,2,end,2,{'type':'cell','criteria':'==','value':2,'format':low})
    return end
sm=sheet('핵심 결과',navy,widths)
selected=[idx[v,n] for n in (1,8,64,256) for v in vs]
end=matrix(sm,'Lighthouse  /  하위 트리 캐시로 서명 시간이 얼마나 줄었나',
    'Apple M2  ·  검증자 키 256개  ·  동시 작업 최대 8개  ·  동일 입력 4조건 교차 측정  ·  캐시 적중 100%인 경우',selected,False)
text(sm,end+2,0,12,'읽는 법과 적용 범위',title,26)
for j,line in enumerate([
 '자체 배수 = 같은 장치의 적용 전 시간 ÷ 적용 후 시간.   단축률 = 1 − 적용 후 시간 ÷ 적용 전 시간.',
 'CPU / GPU는 같은 캐시 조건의 두 장치를 비교한 값이다. 두 장치 모두 빨라져도 이 비율은 낮아질 수 있다.',
 '주요 18개 건수는 20세트, 나머지 238개는 2세트씩 측정했다. 2세트 행은 탐색용이고 반복 수를 옅은 노란색으로 표시했다.',
 '캐시 재생성 시트에는 캐시를 비운 뒤 같은 키의 하위 트리를 다시 계산한 조건과 그때의 대조군을 담았다.',
 'SQLite 기록과 자체 검증을 포함했다. 입력 준비와 키 확장, 네트워크 전파는 제외했다. 자세한 통계와 재현 절차는 보고서를 참조한다.'
],end+3):text(sm,j,0,12,line,tip if j==end+4 else sub,23)
def chart(first,last,which,heading,anchor):
    ch=book.add_chart({'type':'column'})
    for c,color in which:
        ch.add_series({'name':['핵심 결과',4,c], 'categories':['핵심 결과',first,0,last,0],'values':['핵심 결과',first,c,last,c],
            'fill':{'color':color},'border':{'none':True},'gap':80})
    ch.set_title({'name':heading,'name_font':{'size':12,'bold':True,'color':navy}})
    ch.set_legend({'position':'bottom','font':{'size':9}})
    ch.set_y_axis({'min':0,'name':'ms','num_format':'#,##0.0' if first==5 else '#,##0',
                'major_gridlines':{'visible':True,'line':{'color':'#E4EAEE'}}})
    ch.set_chartarea({'border':{'none':True}});ch.set_size({'width':545,'height':268})
    sm.insert_chart(end+9,anchor,ch)
series=[(3,'#9BB6E2'),(4,cpu),(7,'#76CEBA'),(8,gpu)]
chart(5,4+len(vs),series,'한 건을 서명할 때',0)
chart(end-len(vs)+1,end,series,'256건을 모두 서명할 때',7)
sm.fit_to_pages(1,1)
matrix(sheet('주요 18개',gpu,widths),'세 버전  /  주요 18개 건수','캐시 적중 100%  ·  조건별 20회 측정  ·  버전과 서명 건수별로 필터링할 수 있다.',[r for r in H if r['sets']==20])
for v in vs:
    matrix(sheet('v'+v,cpu,widths),'leanVM '+v+'.0  /  서명 건수별 경과 시간','같은 1,024개 리프 범위에 머무는 조건이다. 먼저 실행하는 쪽을 바꾸면서 입력과 리프 번호를 네 조건에 동일하게 배정했다.',[r for r in H if r['version']==v])
matrix(sheet('캐시 재생성',purple,widths),'캐시 재생성  /  하위 트리를 매번 다시 채울 때','주요 18개 건수  ·  4세트  ·  비교 기준은 동일한 재생성 세트에서 캐시를 끄고 실행한 결과다. 음수는 서명 시간이 늘어났다는 뜻이다.',R)
extra=[('version','버전','label'),('n','건수','int'),('sets','세트','int'),('arm','조건','label'),('enter_ms','진입 전','ms'),
 ('db_ms','DB 합계','ms'),('sign_ms','서명','ms'),('verify_ms','자체 검증','ms'),('job_ms','작업 전체','ms'),
 ('db_pct','DB 비중','pct'),('sign_pct','서명 비중','pct'),('job_parallelism','평균 동시 작업','f'),('mean_submissions','평균 제출 횟수','f')]
s=sheet('단계별 평균',gray,[10,10,9,16,13,13,12,13,14,13,13,18,18])
text(s,0,0,12,'캐시 적중 실험  /  요청 한 건이 거친 단계',title,30)
text(s,1,0,12,'각 단계의 요청당 평균 경과 시간(ms)이다. 요청 간 실행이 겹치므로 전체 완료 시간과 구분한다. CPU에서는 Metal 명령을 제출하지 않는다.',note,24)
text(s,2,0,12,'진입 전 대기에는 스트림 순번 대기가 포함된다. 작업 전체는 작업 스레드 진입부터 서명 및 자체 검증이 끝날 때까지다.',sub,23)
for j,(_,name,_) in enumerate(extra):s.write(3,j,name,band[navy])
s.set_row(3,22)
for i,r in enumerate([r for r in S if r['condition']=='hit'],4):
    for j,(key,_,ty) in enumerate(extra):
        val=r[key]
        if ty=='pct':val/=100
        if key=='arm':val={'cpu':'CPU 기존','cpu_cache':'CPU 적용','gpu':'GPU 기존','gpu_cache':'GPU 적용'}[val]
        s.write(i,j,val,cell(ty,(cpu if r['arm'].startswith('cpu') else gpu) if j==3 else None,i%2))
s.freeze_panes(4,4);s.autofilter(3,0,i,12);s.repeat_rows(0,3)
book.close()
print(td/'Lighthouse-B3-cache.xlsx')
