"""Win32 notification area and on-demand status window, in the monitor process."""
import ctypes, json, os, pathlib, sys, time, threading
import win32api as api, win32con as c, win32gui as w

root=pathlib.Path(__file__).resolve().parent
TITLE='ProxyWatch'
CLASS='ProxyWatchStatus01'
CALL,UPDATE,END=c.WM_APP+1,c.WM_APP+2,c.WM_APP+3
restart=w.RegisterWindowMessage('TaskbarCreated')
refresh=threading.Event()
snapshot={}
last=set()
icons=[]
hwnd=0
started=time.monotonic()
ready=False
options={}
save_options=None
def probe_event(s):
    if s.startswith('probe {'):
        try:return json.loads(s[6:])
        except ValueError:return None
    return None
def reason(s):
    probe=probe_event(s)
    if probe:
        return '出口探测失败 · 备用站已恢复' if probe.get('recovered') else '出口探测失败 · 查看各站点详情'
    if s.endswith(' path changed'):return s.split()[0]+' 防火墙路径已过期'
    if s=='path audit failed':return '应用路径检查失败'
    labels={'unexpected exit':'出口与指定 IP 不符','exit unavailable':'出口探测失败',
            'proxy missing':'本地代理端口未监听','proxy settings':'系统代理关闭、不支持或端口不一致',
            'firewall unknown':'无法读取防火墙','exposed TCP':'代理 TCP 监听非回环地址',
            'exposed UDP':'代理 UDP 绑定非回环地址','log failed':'本地日志写入失败'}
    if s in labels:return labels[s]
    if s.startswith('firewall '):return '防火墙未启用 · '+s.split()[-1]
    return s.replace('unexpected TCP','疑似直连').replace('check failed','检测失败')
def notify(data):
    global snapshot
    snapshot=data
    w.PostMessage(hwnd,UPDATE,0,0)
def icon(add=False):
    global last,ready
    issues=snapshot.get('issues',[])
    idx=2 if issues else int(bool(snapshot))
    title=TITLE+' · '+('正在检查','未见异常','需要关注')[idx]
    base=(hwnd,1,w.NIF_ICON|w.NIF_MESSAGE,CALL,icons[idx],"")
    try:
        w.Shell_NotifyIcon(w.NIM_ADD if add or not ready else w.NIM_MODIFY,base)
        ready=True
    except w.error:
        ready=False
        return
    current=set(issues)
    # Give the proxy time to start at sign-in; immediate warnings for unusual connections.
    if current-last and (time.monotonic()-started>=10 or any('unexpected' in x or x.startswith('exposed') for x in current)):
        detail='；'.join(reason(x) for x in sorted(current-last))
        w.Shell_NotifyIcon(w.NIM_MODIFY,(hwnd,1,w.NIF_INFO,CALL,icons[2],title,detail[:220],9000,TITLE,w.NIIF_WARNING))
        last=current
    last.intersection_update(current)
# Single Win32 popup. All coordinates and hit targets share the same DPI transform.
from ctypes import wintypes
user=ctypes.windll.user32
user.SetTimer.argtypes=[wintypes.HWND,ctypes.c_size_t,wintypes.UINT,ctypes.c_void_p]
user.KillTimer.argtypes=[wintypes.HWND,ctypes.c_size_t]
user.GetDpiForWindow.argtypes=[wintypes.HWND]
BUSY=c.WM_APP+4
scale=1
mode='hidden'
page='home'
hot=pressed=selected=''
zones={}
anchor=(0,0)
away=0
inhibit=0
pending=0
requested_at=0
feedback=""
feedback_error=False
history=[]
last_history_probe=""
only_errors=False
offset=0
viewed=None
inmenu=False
width=412
height=552
names=['Claude','Codex','Antigravity','Muse','ClaudeCode']
tags=['Cl','Co','Ag','M','CC']
inks=['FFB18E','90B8FF','90D4FA','C9AEFF','FFB18E']
backs=['47342F','223C5D','1C4052','392E53','47342F']
bg='101822';card='192532';muted='A2B4C6';fg='F2F6FC';green='68E4C0';warn='FFB181';line='2A3949'
def px(n):return round(n*scale)
def rgb(v):return api.RGB(*bytes.fromhex(v))
def repaint():
    if mode!='hidden':w.InvalidateRect(hwnd,None,False)
def box(x,y,b,h,fill,r=0):
    brush=w.CreateSolidBrush(rgb(fill))
    a=w.SelectObject(dc,brush);p=w.SelectObject(dc,w.GetStockObject(c.NULL_PEN))
    w.RoundRect(dc,px(x),px(y),px(x+b)+1,px(y+h)+1,px(2*r),px(2*r))
    w.SelectObject(dc,p);w.SelectObject(dc,a);w.DeleteObject(brush)
def label(v,x,y,b,h=22,size=13,color=fg,bold=False,align=0,symbol=False):
    font=w.LOGFONT();font.lfFaceName='Segoe MDL2 Assets' if symbol else 'Microsoft YaHei UI'
    font.lfHeight=-px(size);font.lfWeight=600 if bold else 400;font.lfQuality=5
    f=w.CreateFontIndirect(font);old=w.SelectObject(dc,f);w.SetTextColor(dc,rgb(color))
    w.DrawText(dc,str(v),-1,(px(x),px(y),px(x+b),px(y+h)),align|c.DT_SINGLELINE|c.DT_VCENTER|c.DT_END_ELLIPSIS|c.DT_NOPREFIX)
    w.SelectObject(dc,old);w.DeleteObject(f)
def glyph(v,x,y,b,h,col=muted,size=15):label(v,x,y,b,h,size,col,False,1,True)
def target(key,x,y,b,h):
    zones[key]=(px(x),px(y),px(x+b),px(y+h))
    return key==hot
def hit(x,y):
    return next((k for k,(a,b,r,d) in reversed(zones.items()) if a<=x<r and b<=y<d),'')
def btn(key,title,x,y,b,h,active=False):
    hover=target(key,x,y,b,h)
    color=('4DB99E' if key==pressed else '90F1D6' if hover else green) if active else ('334958' if hover else '223243')
    box(x,y,b,h,color,8)
    label(title,x,y,b,h,13,'0B302A' if active else fg,True,1)
def title_for(n):
    return 'Claude Code' if n=='ClaudeCode' else n
def draw_summary(issues,apps):
    mini=mode=='hover'
    failed=any(x.startswith('check failed') for x in issues)
    good=green if snapshot else muted
    accent=warn if issues else good
    headline='检测未完成' if failed else ('发现 %d 项异常'%len(issues) if issues else '未见异常' if snapshot else '正在检查')
    if not issues and snapshot:
        headline='未见异常'
    if pending:headline='正在检查…'
    y=14 if mini else 56
    box(16,y,width-32,62,('392A25' if issues else '163338'),12)
    glyph('\uE7BA' if issues else '\uE73E' if snapshot else '\uE895',25,y+10,34,42,accent,23)
    label(headline,65,y+6,width-170,27,17,accent,True)
    label(snapshot.get('time','')[-8:],width-113,y+9,81,20,12,muted,False,2)
    detail=reason(issues[0]) if issues else ('%s 个应用运行中   ·   %s 条 TCP 连接'%(len(apps),sum(v['tcp'] for v in apps.values())) if snapshot else '等待首次采样')
    if not issues and snapshot:detail='本机端口 %s   ·   %d 个应用运行中'%(snapshot.get('port','—'),len(apps))
    if pending:detail='正在核对规则和连接   ·   %d 秒'%int(time.monotonic()-pending)
    label(detail,65,y+31,width-96,24,12,fg)
    if pending:
        length=width-64
        box(32,y+57,length,2,'395462')
        box(32+int((length-60)*(1-abs((time.monotonic()%2)-1))),y+57,60,2,green)
    if target('alerts' if issues else 'checks',16,y,width-32,62):glyph('\uE76C',width-48,y+27,24,24,accent)
    y+=71
    for j,(key,bad) in enumerate([('本机代理',('proxy',)),('端口绑定',('exposed','missing')),('防火墙',('firewall',))]):
        x=18+j*(width-26)/3
        unknown=(j==2 and snapshot.get('auditing')) or failed or not snapshot or ('config unreadable' in issues and j<2)
        col=muted if unknown else warn if any(any(t in s.lower() for t in bad) for s in issues) else green
        if target('checks'+str(j),x,y,(width-26)/3,25):box(x-3,y,(width-29)/3,25,line,6)
        box(x+2,y+8,7,7,col,4)
        label(key,x+16,y,88,23,12,muted)
    y+=30
    ip=snapshot.get('exit_ip')
    bad='unexpected exit' in issues
    match=ip and not bad
    box(16,y,width-32,35,'392A25' if bad else card,8)
    label('代理出口',26,y,65,35,12,muted)
    label(ip or ('探测失败' if ip=='' else '等待检查' if options.get('probe') else '右键开启'),90,y,width-188,35,14,warn if bad else green if match else muted,True)
    label(snapshot.get('verified_at','')[-8:],width-103,y,75,35,12,muted,False,2)
    y+=40
    if not mini:
        label('应用连接',18,y,138,25,14,fg,True)
        label('点击应用查看明细',184,y,width-204,25,12,muted,False,2)
        y+=32
    row=36 if mini else 39
    box(16,y,width-32,row*5,card,11)
    for i,n in enumerate(names):
        d=apps.get(n)
        problem=any(e.startswith(n+' ') or (e.startswith('firewall/path:') and n.lower() in e.lower()) for e in issues)
        if target(n,16,y,width-32,row):box(17,y+1,width-34,row-2,'293F50',8)
        sz=24 if mini else 30
        yy=y+(row-sz)//2
        box(27,yy,sz,sz,backs[i] if d else line,8)
        label(tags[i],27,yy,sz,sz,12,inks[i] if d else muted,True,1)
        label(title_for(n),61 if mini else 69,y,112,row,13,fg if d else muted,True)
        value='暂无数据' if failed else '未运行'
        active=False
        if d:
            active=d['proxy'] or d['tun']
            value='  ·  '.join(k+str(d[id]) for k,id in [('代理 ','proxy'),('虚拟网卡 ','tun')] if d[id]) or ('UDP 待核验' if d['udp'] else '暂无已识别外连')
            if d['other']:value='疑似直连'
        label(value,163,y,width-210,row,12,warn if problem else (green if active else muted),False,2)
        glyph('\uE76C',width-44,y,22,row,muted,11)
        y+=row
        if i!=4:box(66,y-1,width-96,1,line)
    if mini:
        label('仅显示本机连接路径',18,y+5,224,32,12,muted)
        label('ProxyWatch',width-149,y+5,130,32,12,muted,False,2)
    else:label('代理探测结果不能证明单个应用的最终出口',19,y+5,375,28,12,muted)

def read_history():
    global history,last_history_probe
    last_history_probe=snapshot.get("last_probe_diagnosis","")
    history=[]
    for f in (logfile,logfile.with_name('previous.log')):
        if not f.exists():continue
        try:
            for row in reversed(f.read_text(encoding='utf8',errors='replace').splitlines()):
                if len(row)<20:continue
                msg=row[20:]
                history.append((row[:19].replace('T',' '),[] if msg=='checks passed' else [msg] if msg.startswith('probe {') else msg.split(', ')))
        except OSError:history.append(('读取失败',['status write failed']))
def body_details(apps):
    d=apps.get(page)
    label(title_for(page),20,58,250,35,22,fg,True)
    label('进程运行中' if d else '未检测到进程',230,62,159,29,13,green if d else muted,False,2)
    label('最近采样  '+snapshot.get('time','').replace('T',' '),20,96,365,26,13,muted)
    for i,(key,name,desc) in enumerate([('proxy','本机代理','连接到检测中的本机代理端口'),('tun','虚拟网卡','按虚拟网卡名称推断'),('local','本机或内网','回环及非公网目的地址'),('other','其他 TCP','发现时需要核查连接路径'),('udp','UDP 端点','端点数量不等于公网请求数')]):
        y=139+i*61
        box(16,y,width-32,55,card,10)
        label(name,30,y+5,180,22,14,fg,True)
        label(desc,30,y+27,299,22,12,muted)
        label(d[key] if d else '—',320,y,58,55,21,warn if d and key=='other' and d[key] else green if d else muted,True,2)
def checks(issues):
    label('监测范围',18,57,250,38,19,fg,True)
    for j,(title,desc,keys) in enumerate([
        ('本机代理','本机 HTTP 代理端口 %s'%snapshot.get('port','—'),('proxy',)),
        ('端口绑定','检测非回环监听，不代表外网已可访问',('exposed','missing')),
        ('系统防火墙','公用、专用及域配置文件是否启用',('firewall',)),
        ('应用连接','抽查公网 TCP，UDP 仅显示端点数',('TCP unexpected','unexpected TCP')),
        ('出口探测','通过本机代理检测出口 IP',('exit',))]):
        y=104+61*j
        bad=any(any(k in s.lower() for k in keys) for s in issues)
        unknown=(j==2 and snapshot.get('auditing')) or (j==4 and not snapshot.get("verified_at")) or (j==1 and "proxy missing" in issues) or not snapshot or any(s.startswith('check failed') for s in issues)
        box(16,y,380,55,card,10)
        label(title,30,y+5,260,22,14,fg,True)
        label(desc,30,y+27,305,22,12,muted)
        label('未知' if unknown else '需核对' if bad else '通过',307,y,72,55,13,muted if unknown else warn if bad else green,True,2)
    label('连接约 5 秒  ·  出口 60 秒  ·  防火墙 5 分钟',19,413,380,30,12,muted)
def draw_probe_detail(record):
    for i,attempt in enumerate(record.get('attempts',[])[:2]):
        y=104+i*95
        box(16,y,380,87,card,8)
        host=attempt['url'].split('/')[2]
        error=attempt.get('error')
        code=attempt.get('curl_code')
        label(f'{host}   ·   {attempt["elapsed_ms"]/1000:.2f} 秒',27,y+4,358,23,14,warn if error else green,True)
        timing=attempt.get('seconds',{})
        meta=f'curl {code if code is not None else "—"}  ·  HTTP {attempt.get("http") or "—"}'
        if timing:
            meta+=f'  ·  TLS {timing["tls"]:.2f}s  ·  首字节 {timing["first_byte"]:.2f}s'
        label(meta,27,y+28,358,23,12,muted)
        label(error or '收到有效公网 IP',27,y+53,358,25,12,fg)
    btn('copy_probe','复制完整诊断',16,415,134,30)
def draw_history(issues):
    global offset
    if page in ('event','alerts'):
        when,items=viewed if page=='event' else ('当前告警',issues)
        label(when,20,58,370,34,17,fg,True)
        diagnosis=probe_event(items[0]) if items else None
        if diagnosis:
            draw_probe_detail(diagnosis)
            return
        if not items:label('当次检查未发现异常',20,120,362,46,16,green)
        for i,s in enumerate(items[offset:offset+6]):
            y=111+i*49;box(16,y,380,44,card,8)
            label(reason(s),28,y,356,44,13,warn)
        total=len(items);limit=6
    else:
        btn('all','全部记录',16,60,102,32,not only_errors)
        btn('errors','仅看异常',126,60,102,32,only_errors)
        rows=[r for r in history if r[1] or not only_errors]
        total=len(rows);limit=5
        label('共 %d 条'%total,250,60,140,32,13,muted,False,2)
        if not rows:label('暂无记录',0,190,412,40,16,muted,False,1)
        for i,(stamp,err) in enumerate(rows[offset:offset+limit]):
            y=105+61*i
            box(16,y,380,55,'2A4053' if target('log'+str(i),16,y,380,55) else card,9)
            glyph('\uE7BA' if err else '\uE73E',25,y,30,55,warn if err else green,17)
            label(reason(err[0]) if err else '检查通过',62,y+5,298,22,13,fg,True)
            label(stamp,62,y+27,288,22,12,muted)
            glyph('\uE76C',360,y,25,55,muted,12)
    if offset:btn('prev','上一页',16,415,82,30)
    if total>offset+limit:btn('next','下一页',314,415,82,30)
    if total:label('%d / %d'%(offset//limit+1,(total+limit-1)//limit),106,415,200,30,12,muted,False,1)
def draw():
    zones.clear()
    box(0,0,width,height,bg)
    issues=snapshot.get('issues',[]);apps=snapshot.get('apps',{})
    if mode=='hover':
        draw_summary(issues,apps);return
    if page=='home':
        w.DrawIconEx(dc,px(18),px(16),icons[2 if issues else int(bool(snapshot))],px(23),px(23),0,0,c.DI_NORMAL)
        label(TITLE,50,11,196,32,16,fg,True)
    else:
        back=target('back',12,8,160,39)
        glyph('\uE72B',13,8,31,39,green if back else fg)
        label('监测日志' if page=='history' else '事件详情' if page in ('event','alerts') else '检查明细' if page=='checks' else '应用详情',51,8,180,39,16,fg,True)
    glyph('\uE711',358,8,40,38,fg if target('hide',358,8,40,38) else muted,15)
    if page=='home':draw_summary(issues,apps)
    elif page=='checks':checks(issues)
    elif page in names:body_details(apps)
    else:draw_history(issues)
    box(16,458,380,1,line)
    fix=needs_repair() and page in ('home','alerts','Claude','Muse','Codex','Antigravity')
    if repairing:
        message='正在核对路径。请留意修复确认或 Windows 授权窗口。'
    elif pending:
        message=feedback or ('正在复检代理、防火墙与应用连接 · %d 秒'%int(time.monotonic()-pending))
    else:
        message=feedback or ('代理出口探测失败，应用连接状态另见详情。' if 'exit unavailable' in issues else '')
    label(message,19,464,374,27,12,warn if feedback_error and not pending else muted)
    btn('logs','返回概览' if page=='history' else '监测日志',16,500,100 if fix else 130,39)
    if fix:
        btn('repair','正在核对…' if repairing else '修复应用路径',124,500,142,39,True)
    left=274 if fix else 156
    btn('check','检查中…' if pending else '立即检查',left,500,396-left,39,not fix and not pending)
def paint(h):
    global dc
    dest,ps=w.BeginPaint(h)
    try:
        x,y=w.GetClientRect(h)[2:]
        if x<=0 or y<=0:return
        dc=w.CreateCompatibleDC(dest);bitmap=w.CreateCompatibleBitmap(dest,x,y)
        old=w.SelectObject(dc,bitmap)
        try:
            w.SetBkMode(dc,c.TRANSPARENT)
            draw()
            w.BitBlt(dest,0,0,x,y,dc,0,0,c.SRCCOPY)
        finally:
            w.SelectObject(dc,old);w.DeleteObject(bitmap);w.DeleteDC(dc)
    finally:w.EndPaint(h,ps)

def hide():
    global mode,inhibit,hot,pressed
    mode='hidden';hot=pressed='';inhibit=time.monotonic()+.45
    user.KillTimer(hwnd,1);w.ShowWindow(hwnd,c.SW_HIDE)
def display(compact=False):
    global mode,scale,width,height,away,hot,pressed
    mode='hover' if compact else 'panel'
    hot=pressed='';away=0
    width,height=(389,379) if compact else (412,552)
    left,top,right,bottom=api.GetMonitorInfo(api.MonitorFromPoint(anchor,c.MONITOR_DEFAULTTONEAREST))['Work']
    scale=min(user.GetDpiForSystem()/96,(right-left-16)/width,(bottom-top-16)/height)
    x=max(left+8,min(anchor[0]-px(width)+24,right-px(width)-8))
    y=anchor[1]-px(height)-12
    if y<top+6:y=min(bottom-px(height)-8,anchor[1]+12)
    y=max(top+6,min(y,bottom-px(height)-8))
    flags=c.SWP_NOACTIVATE|c.SWP_SHOWWINDOW
    w.SetWindowPos(hwnd,c.HWND_TOPMOST,x,y,px(width),px(height),flags)
    w.SetWindowRgn(hwnd,w.CreateRoundRectRgn(0,0,px(width)+1,px(height)+1,px(26),px(26)),True)
    if not compact:
        try:w.SetForegroundWindow(hwnd)
        except w.error:pass
    user.SetTimer(hwnd,1,140,None)
    repaint()
def goto(dest):
    global page,offset,hot,pressed
    page=dest;offset=0;hot=pressed=''
    if dest=='history':read_history()
    repaint()
REPAIRED=c.WM_APP+9
repairing=False
def needs_repair():
    return repairing or any(x.endswith((' uncovered path',' path changed')) or x.startswith('firewall/path: ') and x.split(': ')[-1] in ('Claude','MuseRoot','MuseFile','MuseChrome','CodexDesktop','CodexMode','CodexCore','Antigravity','AgyHelper','AgyRtc','LanguageServer') for x in snapshot.get('issues',[]))

def repair_command():
    import hashlib
    script=root/'RepairPaths.ps1'
    if hashlib.sha256(script.read_bytes().replace(b'\r\n',b'\n')).hexdigest()!='99550dd04e2fce6f7195ec5017e1782035d7d0f473f20d079f7ba9d87bd6a2a2':
        raise ValueError('helper changed')
    return [os.path.join(os.environ['SystemRoot'],'System32','WindowsPowerShell','v1.0','powershell.exe'),
            '-NoProfile','-NonInteractive','-ExecutionPolicy','RemoteSigned','-File',str(script)]

def run_repair():
    import subprocess,json,re,win32process,win32event,pythoncom
    from win32com.shell import shell,shellcon
    cmd=repair_command()
    plan=json.loads(subprocess.run(cmd,creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True,
                                   check=True,timeout=75).stdout.decode('utf-8-sig'))
    items=plan['items']
    if not items:return 3
    if len(items)>16 or not re.fullmatch('[A-F0-9]{64}',plan['hash']):return 1
    lines=['只更新以下出站阻止规则的程序路径。','']
    for item in items:
        lines.append(item['App']+' · '+item['Name']+' → '+pathlib.Path(item['New']).name)
    lines.extend(['','将备份旧路径并启用 120 秒回滚。非代理连接可能中断。','是否继续？'])
    if w.MessageBox(0,'\n'.join(lines),TITLE,0x40124)!=6:return 2
    pythoncom.CoInitialize()
    try:
        repair_command()
        proc=shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,lpVerb="runas",
            lpFile=cmd[0],lpParameters=subprocess.list2cmdline(cmd[1:]+['-Apply','-Expected',plan['hash']]),nShow=c.SW_HIDE)
        handle=proc['hProcess']
        win32event.WaitForSingleObject(handle,win32event.INFINITE)
        code=win32process.GetExitCodeProcess(handle)
        handle.Close()
        return 1 if code else 0
    finally:pythoncom.CoUninitialize()

def repair_worker():
    try:code=run_repair()
    except Exception as exc:code=2 if getattr(exc,'winerror',None)==1223 else 1
    w.PostMessage(hwnd,REPAIRED,code,0)

def repair():
    global repairing,feedback
    if repairing:
        repaint()
        return
    if pending:
        feedback='复检完成后可再次点击修复。'
        repaint()
        return
    repairing=True
    feedback=''
    repaint()
    threading.Thread(target=repair_worker,daemon=True).start()


def scan():
    global pending,requested_at,feedback,feedback_error
    if pending or repairing:
        repaint()
        return
    pending=requested_at=time.monotonic()
    feedback=''
    feedback_error=False
    refresh.set()
    repaint()
def act(key):
    global only_errors,offset,viewed,feedback,feedback_error
    if key.startswith('checks'):key='checks'
    if mode=='hover':
        display();goto(key if key in names or key in ('alerts','checks') else 'home');return
    if key=='hide':hide()
    elif key=='back':goto('history' if page=='event' else 'home')
    elif key=='logs':goto('home' if page=='history' else 'history')
    elif key=='check':scan()
    elif key=='copy_probe' and viewed:
        import win32clipboard as clipboard
        record=probe_event(viewed[1][0])
        if record:
            try:
                clipboard.OpenClipboard(hwnd)
                try:
                    clipboard.EmptyClipboard()
                    clipboard.SetClipboardText(viewed[0]+'\n'+json.dumps(record,ensure_ascii=False,indent=2),c.CF_UNICODETEXT)
                finally:clipboard.CloseClipboard()
                feedback='完整诊断已复制'
                feedback_error=False
            except w.error:
                feedback='剪贴板正在使用，请稍后重试。'
                feedback_error=True
    elif key=='repair':repair()
    elif key in names or key in ('alerts','checks'):goto(key)
    elif key in ('all','errors'):
        only_errors=key=='errors';offset=0;repaint()
    elif key in ('next','prev'):
        offset+=(1 if key=='next' else -1)*(5 if page=='history' else 6);repaint()
    elif key.startswith('log'):
        rows=[r for r in history if r[1] or not only_errors]
        idx=offset+int(key[3:])
        if idx<len(rows):viewed=rows[idx];goto('event')
def menu():
    global inmenu
    inmenu=True
    m=w.CreatePopupMenu()
    try:
        for i,name in enumerate(['查看状态','立即检查','监测日志','退出本次监测','关闭出口探测' if options.get('probe') else '开启出口探测…','取消固定 IP' if options.get('expected') else '固定当前出口 IP','端口设置…'],1):w.AppendMenu(m,c.MF_STRING,i,name)
        w.AppendMenu(m,c.MF_STRING,8,'检查并修复应用路径…')
        try:w.SetForegroundWindow(hwnd)
        except w.error:pass
        choice=w.TrackPopupMenu(m,c.TPM_RETURNCMD|c.TPM_RIGHTBUTTON,*anchor,0,hwnd,None)
        if choice in (1,2,3):
            display();goto('history' if choice==3 else 'home')
            if choice==2:scan()
        if choice in (5,6,7):
            if choice==5:
                if not options.get('probe') and w.MessageBox(hwnd,'每分钟通过本机代理检测出口。主站为 ipify，失败时会试 Cloudflare。检测服务会看到出口 IP。是否开启？',TITLE,0x24)!=6:return
                options['probe']=not options.get('probe')
            if choice==6:
                if options.get('expected'):options.pop('expected')
                elif snapshot.get('exit_ip') and options.get('probe'):
                    ip=snapshot['exit_ip']
                    if w.MessageBox(hwnd,'将 '+ip+' 设为预期出口，变化时提醒？',TITLE,0x24)!=6:return
                    options['expected']=ip
                else:w.MessageBox(hwnd,'请先开启出口探测并等待成功。',TITLE,64);return
            if choice==7:
                import tkinter as tk
                from tkinter.simpledialog import askinteger
                parent=tk.Tk();parent.withdraw();parent.attributes('-topmost',True)
                try:port=askinteger(TITLE,'HTTP 或混合代理端口（0 自动识别）',initialvalue=options.get('port',0),minvalue=0,maxvalue=65535,parent=parent)
                finally:parent.destroy()
                if port is None:return
                options['port']=port
            try:save_options()
            except OSError:w.MessageBox(hwnd,'本次设置无法保存。',TITLE,48)
            scan()
        if choice==8:
            display();goto('alerts' if snapshot.get('issues') else 'home')
            repair()
        if choice==4 and not repairing:stopfile.touch();refresh.set()
    finally:inmenu=False;w.DestroyMenu(m)
def proc(h,msg,wp,lp):
    global anchor,away,hot,pressed,pending,offset,ready
    global repairing,feedback,feedback_error
    if msg==REPAIRED:
        repairing=False
        if wp==0:
            scan()
        else:
            feedback={2:'已取消路径修复。',3:'应用路径已核对，未找到需要迁移的旧规则。'}.get(wp,'路径核对未完成。请复检，或查看当前告警。')
            feedback_error=wp==1
            repaint()
    elif msg==restart:ready=False;icon(True)
    elif msg==CALL:
        if lp==c.WM_MOUSEMOVE and mode!='panel' and not inmenu:
            if mode=='hidden' and time.monotonic()>=inhibit:
                anchor=w.GetCursorPos();display(True)
            away=0
        elif lp in (c.WM_LBUTTONUP,0x405,0x400):
            anchor=w.GetCursorPos();display();goto('alerts' if lp==0x405 else 'home')
        elif lp==c.WM_RBUTTONUP:
            anchor=w.GetCursorPos();menu()
    elif msg==c.WM_TIMER:
        if mode=='hover' and not inmenu:
            x,y=w.GetCursorPos();a,b,r,d=w.GetWindowRect(h)
            inside=(a<=x<r and b<=y<d) or (abs(x-anchor[0])<21 and abs(y-anchor[1])<21)
            if inside:away=0
            elif not away:away=time.monotonic()
            elif time.monotonic()-away>.35:hide()
        if pending and time.monotonic()-pending>95:
            pending=0
            feedback='复检等待超时，可点击「立即检查」重试。'
            feedback_error=True
            repaint()
        elif pending:
            repaint()
    elif msg==UPDATE:
        icon()
        if pending and snapshot.get('manual_completed_at',0)>=pending:
            pending=0
            issues=snapshot.get('issues',[])
            feedback_error=bool(issues)
            feedback='复检完成 · '+('发现 %d 项，点击上方查看。'%len(issues) if issues else '未见异常')
            if issues and mode=='panel':
                goto('alerts')
        if page=='history' and (pending or snapshot.get('manual') or snapshot.get('issues') or not history or snapshot.get('last_probe_diagnosis','')!=last_history_probe):read_history()
        repaint()
    elif msg==c.WM_PAINT:paint(h)
    elif msg==c.WM_ERASEBKGND:return 1
    elif msg in (c.WM_MOUSEMOVE,c.WM_LBUTTONDOWN,c.WM_LBUTTONUP):
        x,y=lp&65535,(lp>>16)&65535
        key=hit(x,y)
        if msg==c.WM_MOUSEMOVE:
            if hot!=key:hot=key;repaint()
            w.SetCursor(w.LoadCursor(0,32649 if key or mode=='hover' else c.IDC_ARROW))
        elif msg==c.WM_LBUTTONDOWN:
            pressed=key;repaint()
        elif key==pressed:
            pressed='';act(key);repaint()
    elif msg==c.WM_KEYDOWN:
        if wp==c.VK_ESCAPE:hide() if page=='home' else act('back')
        elif wp==c.VK_F5:scan()
    elif msg==c.WM_ACTIVATE and not (wp&65535) and mode=='panel' and not inmenu:hide()
    elif msg==c.WM_CLOSE:hide()
    elif msg==END:w.DestroyWindow(h)
    elif msg==c.WM_DESTROY:
        try:w.Shell_NotifyIcon(w.NIM_DELETE,(h,1))
        finally:w.PostQuitMessage(0)
    else:return w.DefWindowProc(h,msg,wp,lp)
    return 0
def start(worker,stop,log):
    global hwnd,stopfile,logfile
    stopfile=stop;logfile=log
    user.SetProcessDPIAware()
    inst=api.GetModuleHandle(None)
    for n in ['waiting','ok','warning']:
        icons.append(w.LoadImage(0,str(root/(n+'.ico')),c.IMAGE_ICON,32,32,c.LR_LOADFROMFILE))
    wc=w.WNDCLASS();wc.hInstance=inst;wc.lpszClassName=CLASS;wc.lpfnWndProc=proc
    wc.hCursor=w.LoadCursor(0,c.IDC_ARROW);wc.hIcon=icons[1]
    w.RegisterClass(wc)
    hwnd=w.CreateWindowEx(c.WS_EX_TOOLWINDOW,CLASS,TITLE,c.WS_POPUP,0,0,412,552,0,0,inst,None)
    icon(True)
    def run():
        try:worker()
        finally:w.PostMessage(hwnd,END,0,0)
    threading.Thread(target=run,daemon=True).start()
    w.PumpMessages()