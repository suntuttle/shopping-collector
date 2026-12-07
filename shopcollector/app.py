from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .core import CHANNELS, atomic_json, default_home, resource
from .service import Service
from .workbench import OrderWorkbench
from .inbox import Inbox
from .tabbar import WorkspaceTabs
from . import __version__
from .cs import collect_cs, cs_due_channels, ensure_tables

FIELDS = {
    'naver': [('client_id','애플리케이션 ID'),('client_secret','애플리케이션 시크릿'),('account_id','위임 판매자 ID (자기 스토어는 공란)')],
    'coupang': [('vendor_id','업체코드 (Vendor ID)'),('access_key','Access Key'),('secret_key','Secret Key')],
    '11st': [('api_key','Open API Key')],
    'auction': [('master_id','ESM 마스터 ID'),('seller_id','옥션 판매자 ID'),('secret_key','Secret Key'),('issuer','토큰 발행자 (기본 www.esmplus.com)')],
    'gmarket': [('master_id','ESM 마스터 ID'),('seller_id','G마켓 판매자 ID'),('secret_key','Secret Key'),('issuer','토큰 발행자 (기본 www.esmplus.com)')],
    'kakao': [('admin_key','연동대행사 ADMIN 키'),('seller_key','판매자 API 인증키 (REST API 키)')],
}

CLOSE_ACTIONS={'매번 물어보기':'ask','프로그램 종료':'exit','백그라운드로':'background'}


def startup_enabled():
    if os.name != 'nt':
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
            return bool(winreg.QueryValueEx(key,'ShoppingCollector')[0])
    except OSError:
        return False


def set_startup(enabled):
    if os.name != 'nt':
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
        if enabled:
            if getattr(sys,'frozen',False):
                args = [sys.executable,'--background']
            else:
                pythonw = Path(sys.executable).with_name('pythonw.exe')
                args = [str(pythonw), str(resource('main.py')), '--background']
            winreg.SetValueEx(key,'ShoppingCollector',0,winreg.REG_SZ,subprocess.list2cmdline(args))
        else:
            try:
                winreg.DeleteValue(key,'ShoppingCollector')
            except FileNotFoundError:
                pass


class App:
    def __init__(self, root, home=None, background=False):
        self.root = root
        self.home = Path(home or default_home()).resolve()
        self.q = queue.Queue()
        self.busy = False
        self.active_task = ''
        self.pending_collection = None
        self.next_auto = 0
        self.service = Service(self.home, notify=lambda s:self.q.put(('progress',s)))
        self.root.title('쇼핑몰 주문 수집 · 송장 등록 v' + __version__)
        self.window_icons={size:tk.PhotoImage(master=root,data=resource(f'assets/app-{size}.png').read_bytes(),format='png') for size in (16,32,48,64,128,256)}
        self.root.iconphoto(True,*self.window_icons.values())
        if os.name=='nt':
            icon_path=str(resource('assets/app.ico'))
            self.root.iconbitmap(default=icon_path)
            self.root.iconbitmap(icon_path)
        self.root.geometry('1600x900')
        self.root.minsize(1180,720)
        self.root.configure(bg='white')
        self.root.option_add('*Font',('맑은 고딕',9))
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TFrame',background='white')
        style.configure('TLabel',background='white',foreground='#334354')
        style.configure('TButton',padding=(10,6),background='white',foreground='#0757bc',bordercolor='#d6dce2',font=('맑은 고딕',9))
        style.map('TButton',background=[('active','#eaf3ff')])
        style.configure('Accent.TButton',background='#005bc8',foreground='white',font=('맑은 고딕',9,'bold'))
        style.map('Accent.TButton',background=[('disabled','#e6ebf0'),('active','#00499e')],foreground=[('disabled','#9aa5af')])
        style.configure('Treeview',rowheight=29,font=('맑은 고딕',9),background='white',fieldbackground='white',bordercolor='#d8dfe5')
        style.map('Treeview',background=[('selected','#dcecff')],foreground=[('selected','#06458e')])
        style.configure('Treeview.Heading',background='#4b657d',foreground='white',font=('맑은 고딕',9,'bold'),padding=(8,10),relief='flat')
        style.map('Treeview.Heading',background=[('active','#405b74')])
        style.configure('Workspace.TNotebook',background='white',borderwidth=0,tabmargins=0,
                        bordercolor='white',lightcolor='white',darkcolor='white')
        style.layout('Workspace.TNotebook.Tab',[])
        top=tk.Frame(root,bg='#061345',height=44)
        top.pack(fill='x');top.pack_propagate(False)
        tk.Label(top,image=self.window_icons[32],bg='#061345').pack(side='left',padx=13)
        tk.Label(top,text='판매자센터',bg='white',fg='#061345',padx=12,pady=4,font=('맑은 고딕',9,'bold')).pack(side='left',padx=8)
        tk.Label(top,text='쇼핑몰 통합관리   |   주문 · 출고 · 배송 · 문의',bg='#061345',fg='white').pack(side='left',padx=26)
        tk.Button(top,text='↻  퀵수집',command=lambda:self.collection_dialog('quick'),bg='#075bc2',fg='white',relief='flat',padx=14).pack(side='right',padx=12,pady=8)
        tk.Label(top,text='v'+__version__,bg='#061345',fg='#b8cbe8').pack(side='right',padx=8)
        self.task_status=tk.StringVar(value='대기 중')
        tk.Label(top,textvariable=self.task_status,bg='#061345',fg='#b8cbe8').pack(side='right',padx=12)
        workspace=tk.Frame(root,bg='white');workspace.pack(fill='both',expand=True)
        rail=tk.Frame(workspace,bg='#064398',width=58);rail.pack(side='left',fill='y');rail.pack_propagate(False)
        panel=tk.Frame(workspace,bg='white')
        panel.pack(side='left',fill='both',expand=True)
        self.notebook=ttk.Notebook(panel,style='Workspace.TNotebook')
        self.tabbar=WorkspaceTabs(panel,self.notebook)
        self.tabbar.pack(fill='x')
        self.notebook.pack(fill='both',expand=True)
        self.order_tabs={key:ttk.Frame(self.notebook) for key in ('all','new','outbound','delivery')}
        self.orders_tab=self.order_tabs['all']
        self.invoice_tab=self.order_tabs['outbound']
        self.settings_tab=ttk.Frame(self.notebook,padding=12)
        self.log_tab=ttk.Frame(self.notebook,padding=12)
        self.inquiries_tab=ttk.Frame(self.notebook)
        self.claims_tab=ttk.Frame(self.notebook)
        for frame,label in [(self.orders_tab,'전체 주문 조회'),(self.order_tabs['new'],'신규주문'),(self.invoice_tab,'출고관리'),(self.order_tabs['delivery'],'배송관리'),(self.inquiries_tab,'문의 관리'),(self.claims_tab,'클레임 관리'),(self.settings_tab,'쇼핑몰 계정 관리'),(self.log_tab,'작업 관리')]:
            self.notebook.add(frame,text=label)
        self.rail_buttons={}
        for label,frame in [('주문',self.order_tabs['new']),('출고',self.invoice_tab),('배송',self.order_tabs['delivery']),('문의',self.inquiries_tab),('클레임',self.claims_tab),('설정',self.settings_tab),('작업',self.log_tab)]:
            button=tk.Button(rail,text=label,command=lambda f=frame:self.notebook.select(f),bg='#064398',fg='white',activebackground='#005cc6',activeforeground='white',relief='flat',font=('맑은 고딕',10,'bold'),pady=18)
            button.pack(fill='x',pady=(0,1));self.rail_buttons[str(frame)]=button
        self.notebook.bind('<<NotebookTabChanged>>',self.tab_changed)
        self.empty_tables=[]
        self.workbench=OrderWorkbench(self,self.order_tabs)
        self.make_settings()
        self.make_logs()
        ensure_tables(self.service.db)
        self.inboxes={group:Inbox(self,frame,group) for frame,group in [(self.inquiries_tab,'inquiries'),(self.claims_tab,'claims')]}
        footer=ttk.Frame(root,padding=(24,4,24,12))
        footer.pack(side='bottom',fill='x')
        self.status=tk.StringVar(value='신규주문에서 주문수집을 시작하세요. 계정 연결은 쇼핑몰 계정 관리에서 설정합니다.')
        self.progress=ttk.Progressbar(footer,mode='indeterminate',length=70)
        self.progress.pack(side='left',padx=(0,10))
        ttk.Label(footer,textvariable=self.status,wraplength=1000).pack(side='left')
        self.root.protocol('WM_DELETE_WINDOW',self.request_close)
        self.notebook.select(self.order_tabs['new'])
        self.refresh()
        self.root.after(500,self.tick)
        if background:
            self.root.withdraw()

    def tab_changed(self,event=None):
        self.tabbar.redraw()
        for inbox in getattr(self,'inboxes',{}).values():inbox.save(quiet=True)
        selected=self.notebook.select()
        for frame,button in self.rail_buttons.items():
            button.configure(bg='#005fd0' if frame==selected else '#064398')

    def update_empty_tables(self):
        self.empty_tables=[pair for pair in self.empty_tables if pair[0].winfo_exists()]
        for tree,label in self.empty_tables:
            if tree.get_children():label.place_forget()
            else:label.place(relx=.5,rely=.5,anchor='center')

    def table(self,parent,columns,widths):
        frame=ttk.Frame(parent)
        frame.pack(fill='both',expand=True,pady=(6,4))
        tree=ttk.Treeview(frame,columns=[str(i) for i in range(len(columns))],show='headings',selectmode='extended')
        for i,(name,width) in enumerate(zip(columns,widths)):
            tree.heading(str(i),text=name,command=lambda col=str(i):self.sort_table(tree,col))
            tree.column(str(i),width=width,minwidth=55,stretch=(i==len(columns)-1))
        y=ttk.Scrollbar(frame,orient='vertical',command=tree.yview)
        x=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview)
        tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        tree.grid(row=0,column=0,sticky='nsew')
        empty=tk.Label(tree,text='데이터가 없습니다.',bg='white',fg='#a0a6ad',font=('맑은 고딕',14))
        self.empty_tables.append((tree,empty))
        y.grid(row=0,column=1,sticky='ns')
        x.grid(row=1,column=0,sticky='ew')
        frame.columnconfigure(0,weight=1)
        frame.rowconfigure(0,weight=1)
        tree.tag_configure('error',foreground='#A13C35')
        tree.tag_configure('ok',foreground='#0E7771')
        tree.tag_configure('stripe',background='#f2f4f6')
        return tree

    def sort_table(self,tree,column):
        reverse=getattr(tree,'sort_order',(None,True))==(column,False)
        values=[(tree.set(item,column),item) for item in tree.get_children()]
        try:values.sort(key=lambda pair:Decimal(pair[0]),reverse=reverse)
        except (ValueError,InvalidOperation):values.sort(key=lambda pair:pair[0].casefold(),reverse=reverse)
        for index,(_,item) in enumerate(values):tree.move(item,'',index)
        tree.sort_order=(column,reverse)

    def make_settings(self):
        outer=self.settings_tab
        canvas=tk.Canvas(outer,bg='white',highlightthickness=0)
        scrollbar=ttk.Scrollbar(outer,orient='vertical',command=canvas.yview)
        scrollbar.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        f=ttk.Frame(canvas)
        handle=canvas.create_window((0,0),window=f,anchor='nw')
        f.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(handle,width=e.width))
        canvas.bind('<MouseWheel>',lambda e:canvas.yview_scroll(int(-e.delta/120),'units'))
        def scroll_settings(event):
            if self.notebook.select()==str(self.settings_tab) and event.widget.winfo_class() not in ('TCombobox','TSpinbox','Listbox'):
                canvas.yview_scroll(int(-event.delta/120),'units')
                return 'break'
        self.root.bind('<MouseWheel>',scroll_settings,add='+')
        split=ttk.Frame(f)
        split.pack(fill='both',expand=True)
        left=ttk.Frame(split,width=230)
        left.pack(side='left',fill='y',padx=(0,22))
        ttk.Label(left,text='판매채널',font=('맑은 고딕',12,'bold')).pack(anchor='w',pady=(0,10))
        self.channel_list=tk.Listbox(left,height=8,exportselection=False,font=('맑은 고딕',11),width=25,bg='white',bd=0,highlightthickness=1,selectbackground='#005bc8',activestyle='none')
        for label in CHANNELS.values():
            self.channel_list.insert('end',label)
        self.channel_list.pack(fill='x')
        self.channel_list.bind('<<ListboxSelect>>',self.select_channel)
        self.enabled_vars={c:tk.BooleanVar(value=self.service.settings.data['enabled'].get(c,False)) for c in CHANNELS}
        ttk.Label(left,text='예약 수집',font=('맑은 고딕',12,'bold')).pack(anchor='w',pady=(22,8))
        self.schedule_var=tk.BooleanVar(value=self.service.settings.data['schedule'])
        ttk.Checkbutton(left,text='매일 자동 수집 사용',variable=self.schedule_var).pack(anchor='w')
        self.time_var=tk.StringVar(value=self.service.settings.data['time'])
        line=ttk.Frame(left)
        line.pack(fill='x',pady=8)
        ttk.Label(line,text='한국 시간').pack(side='left')
        ttk.Entry(line,textvariable=self.time_var,width=9).pack(side='right')
        self.startup_var=tk.BooleanVar(value=startup_enabled())
        ttk.Checkbutton(left,text='Windows 로그인 시 실행',variable=self.startup_var).pack(anchor='w')
        self.cs_schedule_var=tk.BooleanVar(value=self.service.settings.data.get('cs_schedule',True))
        ttk.Checkbutton(left,text='문의·교환·반품도 예약 수집',variable=self.cs_schedule_var).pack(anchor='w')
        ttk.Label(left,text='PC 종료·절전 중에는 실행하지 않습니다.\n다시 켠 뒤 놓친 당일 작업을 수행합니다.',wraplength=230).pack(anchor='w',pady=10)
        ttk.Button(left,text='설정 저장',style='Accent.TButton',command=self.save_settings).pack(fill='x',pady=12)
        self.config_panel=ttk.Frame(split)
        self.config_panel.pack(side='left',fill='both',expand=True)
        self.channel_frames={}
        self.entries={}
        self.nickname_vars={c:tk.StringVar(value=self.service.settings.data.get('nicknames',{}).get(c,label)) for c,label in CHANNELS.items()}
        for c,label in CHANNELS.items():
            frame=ttk.Frame(self.config_panel)
            self.channel_frames[c]=frame
            ttk.Label(frame,text=label,font=('맑은 고딕',15,'bold')).pack(anchor='w',pady=(0,10))
            ttk.Checkbutton(frame,text='이 채널 주문 수집 및 송장 등록 사용',variable=self.enabled_vars[c]).pack(anchor='w',pady=(0,12))
            ttk.Label(frame,text='주문자명 앞에 붙일 별명 (공란이면 붙이지 않음)').pack(anchor='w',pady=(0,3))
            ttk.Entry(frame,textvariable=self.nickname_vars[c],width=65).pack(anchor='w',fill='x',pady=(0,6))
            values=self.service.settings.credentials(c)
            self.entries[c]={}
            for key,caption in FIELDS[c]:
                ttk.Label(frame,text=caption).pack(anchor='w',pady=(6,3))
                v=tk.StringVar(value=values.get(key,''))
                self.entries[c][key]=v
                secret=key in ('client_secret','secret_key','api_key','admin_key','seller_key','access_key')
                ttk.Entry(frame,textvariable=v,show='●' if secret else '',width=65).pack(anchor='w',fill='x')
            ttk.Button(frame,text='저장하고 연결 테스트 (조회만)',command=lambda channel=c:self.test_channel(channel)).pack(anchor='w',pady=14)
            help_text='인증정보는 현재 Windows 사용자 계정으로 암호화하여 PC에 저장합니다. API 호출 허용 IP를 등록해 주세요.'
            if c=='kakao':
                help_text+='\n카카오톡스토어는 판매자 키만으로 호출할 수 없습니다. 권한 있는 연동대행사 앱의 ADMIN 키와 판매자 연결이 필요합니다.'
            if c=='11st':
                help_text+='\n11번가는 실제 응답 필드·상태를 연결 테스트 후 검증해야 합니다. 인식하지 못하는 주문 상태는 발송하지 않습니다.'
            ttk.Label(frame,text=help_text,wraplength=700).pack(anchor='w',pady=4)
        bottom=ttk.Frame(f)
        bottom.pack(fill='x',pady=(12,0))
        ttk.Label(bottom,text='엑셀 저장 위치').grid(row=0,column=0,sticky='w')
        self.output_var=tk.StringVar(value=self.service.settings.data['output_dir'])
        ttk.Entry(bottom,textvariable=self.output_var,width=70).grid(row=0,column=1,padx=10,sticky='ew')
        ttk.Button(bottom,text='폴더 선택',command=self.pick_output).grid(row=0,column=2)
        ttk.Button(bottom,text='주문 엑셀 양식 설정',command=self.edit_order_layout).grid(row=1,column=2,padx=8)
        ttk.Label(bottom,text='최초 수집 기간 (일)').grid(row=1,column=0,sticky='w',pady=8)
        self.days_var=tk.StringVar(value=str(self.service.settings.data['lookback_days']))
        ttk.Spinbox(bottom,from_=1,to=90,textvariable=self.days_var,width=7).grid(row=1,column=1,sticky='w',padx=10)
        self.amount_var=tk.StringVar(value=self.service.settings.data['amount_mode'])
        ttk.Checkbutton(bottom,text='금액 열을 0으로 출력',variable=self.amount_var,onvalue='zero',offvalue='api').grid(row=1,column=1,sticky='e')
        ttk.Label(bottom,text='CS 수집 기간 (일)').grid(row=2,column=0,sticky='w')
        self.cs_days_var=tk.StringVar(value=str(self.service.settings.data.get('cs_days',30)))
        ttk.Spinbox(bottom,from_=1,to=90,textvariable=self.cs_days_var,width=7).grid(row=2,column=1,sticky='w',padx=10)
        ttk.Label(bottom,text='X 버튼 동작').grid(row=3,column=0,sticky='w',pady=8)
        action=self.service.settings.data.get('close_action','ask')
        self.close_action_var=tk.StringVar(value=next((label for label,value in CLOSE_ACTIONS.items() if value==action),'매번 물어보기'))
        ttk.Combobox(bottom,textvariable=self.close_action_var,values=list(CLOSE_ACTIONS),state='readonly',width=20).grid(row=3,column=1,sticky='w',padx=10)
        bottom.columnconfigure(1,weight=1)
        self.channel_list.selection_set(0)
        self.select_channel()

    def make_logs(self):
        f=self.log_tab
        bar=ttk.Frame(f)
        bar.pack(fill='x')
        ttk.Label(bar,text='최근 실행 기록',font=('맑은 고딕',13,'bold')).pack(side='left')
        ttk.Button(bar,text='새로고침',command=self.refresh).pack(side='right')
        ttk.Button(bar,text='데이터 폴더 열기',command=lambda:os.startfile(self.home)).pack(side='right',padx=8)
        ttk.Button(bar,text='업데이트 확인',command=self.check_updates).pack(side='right',padx=8)
        self.log_tree=self.table(f,['시간','구분','내용'],[200,90,800])

    def collect_cs(self):
        self.collection_dialog('cs')

    def import_manual_orders(self):
        if self.busy:return
        from .manual_orders import preview_orders,import_orders,default_prefix
        source=filedialog.askopenfilename(title='쇼핑몰 원본 주문 엑셀 선택',filetypes=[('Excel 파일','*.xlsx')])
        if not source:return
        window=tk.Toplevel(self.root);window.title('엑셀 주문 가져오기');window.geometry('580x285');window.transient(self.root)
        body=ttk.Frame(window,padding=20);body.pack(fill='both',expand=True)
        ttk.Label(body,text=Path(source).name,font=('맑은 고딕',11,'bold')).pack(anchor='w',pady=(0,8))
        channel=tk.StringVar(value=CHANNELS['gmarket']);prefix=tk.StringVar(value=default_prefix('gmarket'))
        selector=ttk.Combobox(body,textvariable=channel,values=list(CHANNELS.values()),state='readonly');selector.pack(fill='x',pady=4)
        def selected_channel():return next(c for c,label in CHANNELS.items() if label==channel.get())
        selector.bind('<<ComboboxSelected>>',lambda _:prefix.set(default_prefix(selected_channel())))
        ttk.Label(body,text='주문자명·수령자명·배송메모 앞에 붙일 채널 표시').pack(anchor='w',pady=(8,2))
        ttk.Entry(body,textvariable=prefix).pack(fill='x')
        common=tk.BooleanVar(value=not self.service.settings.data.get('order_export_layout'))
        ttk.Checkbutton(body,text='공통 14열 출력 양식 적용 (기존 양식 설정 변경)',variable=common).pack(anchor='w',pady=8)
        def show(manifest):
            if not window.winfo_exists():return
            window.destroy()
            dialog=tk.Toplevel(self.root);dialog.title('수동 주문 검증 결과');dialog.geometry('1000x540');dialog.transient(self.root)
            frame=ttk.Frame(dialog,padding=15);frame.pack(fill='both',expand=True)
            valid=sum(row['order'] is not None for row in manifest['rows'])
            ttk.Label(frame,text=f"전체 {len(manifest['rows'])}행 · 가져오기 가능 {valid}행 · API 주문과 같은 목록에 저장합니다.").pack(anchor='w',pady=6)
            table=self.table(frame,['시트 / 행','주문번호','수령자','상품명 / 옵션','검증 결과'],[130,180,140,320,250])
            for row in manifest['rows']:
                order=row['order']
                table.insert('','end',values=[f"{row['sheet']} / {row['row']}",order.order_id if order else '',order.receiver if order else '',
                                              (order.product+' / '+order.option) if order else '',row['error'] or '가져오기 가능'])
            def close():
                self.empty_tables=[pair for pair in self.empty_tables if pair[0]!=table];dialog.destroy()
            def accept():
                use_common=common.get();close()
                def done(result):
                    self.notebook.select(self.order_tabs['new'])
                    self.status.set(f"수동 주문 신규 {result['added']} · 변경 {result['updated']} · 중복/출력 이력 제외 {result['skipped']} · 오류 {result['errors']}건. API 주문과 함께 선택해 출고지시·엑셀 다운로드하세요.")
                self.run('수동 엑셀 주문 가져오기',lambda:import_orders(self.service,manifest,use_common),done)
            ttk.Button(frame,text='가져오기',style='Accent.TButton',command=accept,state='normal' if valid else 'disabled').pack(side='right',pady=8)
            ttk.Button(frame,text='닫기',command=close).pack(side='right',padx=8)
            dialog.protocol('WM_DELETE_WINDOW',close)
        def preview():
            c=selected_channel();value=prefix.get()
            self.run('엑셀 주문 검증',lambda:preview_orders(source,c,value),show)
        ttk.Button(body,text='미리보기·검증',style='Accent.TButton',command=preview).pack(side='right',pady=6)

    def check_updates(self):
        if self.busy or self.pending_collection is not None:
            messagebox.showinfo('작업 중','진행 중이거나 대기 중인 작업을 완료한 뒤 업데이트해 주세요.');return
        from .updating import handoff,managed_paths
        if managed_paths() is None:
            messagebox.showinfo('업데이트','최초 설치 패키지로 설치한 프로그램에서 업데이트할 수 있습니다.');return
        if not messagebox.askyesno('업데이트 확인','문의 초안과 메모를 저장하고 프로그램을 종료한 뒤 업데이트를 확인합니다.\n확인·설치가 끝나면 다시 실행합니다. 계속할까요?'):return
        try:
            for inbox in self.inboxes.values():inbox.save(quiet=True)
            handoff(self.home)
        except Exception as e:
            messagebox.showerror('업데이트 시작 실패',self.service.safe_error(e));return
        self.root.destroy()

    def select_channel(self,event=None):
        selected=self.channel_list.curselection()
        if not selected:
            return
        for frame in self.channel_frames.values():
            frame.pack_forget()
        self.channel_frames[list(CHANNELS)[selected[0]]].pack(fill='both',expand=True)

    def pick_output(self):
        p=filedialog.askdirectory(title='엑셀 저장 폴더 선택')
        if p:
            self.output_var.set(p)

    def edit_order_layout(self):
        from .layout_editor import LayoutEditor
        existing=getattr(self,'layout_editor',None)
        if existing is not None and existing.window.winfo_exists():
            existing.window.lift();return
        self.layout_editor=LayoutEditor(self)

    def save_settings(self,silent=False):
        if self.busy:
            if not silent:
                messagebox.showinfo('작업 중','진행 중인 작업이 완료된 후 설정을 변경해 주세요.')
            return False
        try:
            time_value=self.time_var.get().strip()
            if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',time_value):
                raise ValueError('수집 시간은 09:30처럼 HH:MM 형식으로 입력해 주세요.')
            days=int(self.days_var.get())
            if not 1<=days<=90:
                raise ValueError('수집 기간은 1~90일이어야 합니다.')
            cs_days=int(self.cs_days_var.get())
            if not 1<=cs_days<=90:raise ValueError('CS 수집 기간은 1~90일이어야 합니다.')
            output=Path(self.output_var.get().strip())
            if not output.is_absolute():
                raise ValueError('엑셀 저장 위치는 전체 폴더 경로로 지정해 주세요.')
            output.mkdir(parents=True,exist_ok=True)
            s=self.service.settings
            s.data.update(time=time_value,schedule=self.schedule_var.get(),lookback_days=days,
                          cs_days=cs_days,cs_schedule=self.cs_schedule_var.get(),close_action=CLOSE_ACTIONS[self.close_action_var.get()],
                          nicknames={c:v.get().strip() for c,v in self.nickname_vars.items()},
                          output_dir=str(output),amount_mode=self.amount_var.get(),enabled={c:v.get() for c,v in self.enabled_vars.items()})
            s.secrets={c:{k:v.get().strip() for k,v in fields.items()} for c,fields in self.entries.items()}
            s.save()
            set_startup(self.startup_var.get())
            self.refresh()
            if not silent:
                self.status.set('설정을 저장했습니다. 인증정보는 Windows 사용자 계정에 묶여 암호화됩니다.')
            return True
        except Exception as e:
            messagebox.showerror('설정 저장 실패',self.service.safe_error(e))
            return False

    def run(self,label,fn,done=None,quiet=False):
        if self.busy:
            if not quiet:
                messagebox.showinfo('작업 중',self.active_task+' 진행 중입니다. 작업 관리에서 진행 내용을 확인할 수 있습니다.')
            return
        self.busy=True
        self.active_task=label
        def worker():
            try:
                result=fn()
                self.q.put(('done',(label,result,done,quiet)))
            except Exception as e:
                self.q.put(('error',(label,self.service.safe_error(e),quiet)))
        try:
            self.status.set(label+' 중…')
            self.task_status.set(label+' 진행 중')
            self.progress.start(12)
            for key in self.workbench.views:self.workbench.selection_changed(key)
            self.service.log(label+' 시작')
            threading.Thread(target=worker,daemon=True).start()
        except Exception:
            self.busy=False
            self.active_task=''
            self.progress.stop()
            self.task_status.set('작업 시작 실패 · 다시 실행하세요')
            raise

    def collect(self):
        self.collection_dialog('orders')

    def collection_dialog(self,kind='orders'):
        window=tk.Toplevel(self.root);window.title('퀵수집 작업 설정' if kind=='quick' else '문의·클레임 수집' if kind=='cs' else '주문수집');window.geometry('580x570');window.transient(self.root)
        body=ttk.Frame(window,padding=20);body.pack(fill='both',expand=True)
        if self.busy:
            ttk.Label(body,text=self.active_task+' 진행 중 · 수집 시작을 누르면 현재 작업 완료 후 실행합니다.',wraplength=530,foreground='#0757bc').pack(anchor='w',pady=(0,8))
        ttk.Label(body,text='대상 쇼핑몰을 선택하세요.',font=('맑은 고딕',12,'bold')).pack(anchor='w')
        ttk.Label(body,text='계정 관리에서 사용 설정한 쇼핑몰만 선택할 수 있습니다.').pack(anchor='w',pady=(4,12))
        variables={}
        for c,label in CHANNELS.items():
            enabled=self.enabled_vars[c].get();variables[c]=tk.BooleanVar(value=enabled)
            ttk.Checkbutton(body,text=label,variable=variables[c],state='normal' if enabled else 'disabled').pack(anchor='w',pady=3)
        orders=tk.BooleanVar(value=kind in ('orders','quick'));sync=tk.BooleanVar(value=kind=='quick');cs=tk.BooleanVar(value=kind in ('cs','quick'))
        if kind=='quick':
            options=ttk.Frame(body);options.pack(fill='x',pady=(12,0))
            for label,var in [('신규 주문수집',orders),('기존 주문동기화',sync),('문의·클레임 수집',cs)]:ttk.Checkbutton(options,text=label,variable=var).pack(side='left',padx=(0,12))
        tasks=ttk.Frame(body);tasks.pack(fill='x',pady=15)
        ttk.Label(tasks,text='조회 기간 (최근 일수)').pack(side='left')
        days=tk.StringVar(value=str(self.service.settings.data.get('cs_days',30) if kind=='cs' else self.service.settings.data['lookback_days']))
        ttk.Spinbox(tasks,from_=1,to=90,textvariable=days,width=5).pack(side='left',padx=10)
        ttk.Label(body,text='주문수집은 목록을 가져오는 단계입니다. 출고지시와 엑셀 다운로드는 수집 후 별도로 진행합니다.\n문의·클레임은 조회만 수행하며 쇼핑몰에 답변·승인 요청을 보내지 않습니다.',wraplength=530,foreground='#697b8d').pack(anchor='w',pady=12)
        def start():
            channels=[c for c,v in variables.items() if v.get() and self.enabled_vars[c].get()]
            try:
                count=int(days.get())
                if not 1<=count<=90:raise ValueError()
            except ValueError:
                messagebox.showerror('조회 기간','조회 기간은 1~90일로 입력해 주세요.',parent=window);return
            if not channels:
                messagebox.showinfo('쇼핑몰 선택','수집할 쇼핑몰을 선택해 주세요. 계정 연결이 필요하면 쇼핑몰 계정 관리에서 설정해 주세요.',parent=window);return
            do_orders,do_sync,do_cs=orders.get(),sync.get(),cs.get()
            if not any((do_orders,do_sync,do_cs)):
                messagebox.showinfo('작업 선택','실행할 작업을 선택해 주세요.',parent=window);return
            def work():
                if do_orders:self.service.collect(channels=channels,days=count,auto_export=False)
                if do_sync:self.service.sync_orders(channels)
                if do_cs:collect_cs(self.service,channels=channels,days=count)
            def done(_):
                self.notebook.select(self.order_tabs['new'] if do_orders else self.inquiries_tab if do_cs else self.orders_tab)
                self.status.set('작업 완료 · 쇼핑몰별 성공·실패 및 처리 내용은 작업 관리에서 확인하세요.')
            label='퀵수집' if kind=='quick' else '문의·클레임 수집' if kind=='cs' else '주문수집'
            if self.busy:
                if self.pending_collection is not None:
                    messagebox.showinfo('수집 대기 중','이미 수집 작업 1개가 대기 중입니다. 작업 관리에서 진행 내용을 확인해 주세요.',parent=window);return
                self.pending_collection=(label,work,done)
                self.task_status.set(self.active_task+' 진행 중 · '+label+' 대기')
                self.status.set(label+'을 대기열에 추가했습니다. 현재 작업 완료 후 자동 실행합니다.')
            else:
                if not self.save_settings(silent=True):return
                self.run(label,work,done)
            window.destroy()
        ttk.Button(body,text='수집 시작',style='Accent.TButton',command=start).pack(side='right',pady=10)
        ttk.Button(body,text='취소',command=window.destroy).pack(side='right',padx=10)

    def export_done(self,path):
        if path:
            messagebox.showinfo('엑셀 생성 완료',f'플레이오토에 업로드할 파일을 저장했습니다.\n\n{path}')
        else:
            messagebox.showinfo('엑셀 생성','새로 출력할 주문이 없습니다. 제외 사유는 실행 기록에서 확인할 수 있습니다.')

    def test_channel(self,c):
        if self.save_settings(silent=True):
            def work():
                result=self.service.api(c).test()
                self.service.log(CHANNELS[c]+': '+result)
                return result
            self.run('API 연결 테스트',work,lambda result:messagebox.showinfo(CHANNELS[c],result))

    def open_output(self):
        p=Path(self.service.settings.data['output_dir'])
        p.mkdir(parents=True,exist_ok=True)
        os.startfile(p)

    def refresh(self):
        self.workbench.refresh()
        self.refresh_logs()
        for inbox in getattr(self,'inboxes',{}).values():inbox.refresh()
        self.update_empty_tables()

    def refresh_logs(self):
        self.log_tree.delete(*self.log_tree.get_children())
        for r in self.service.db.events():
            self.log_tree.insert('','end',values=[r['at'],r['level'],r['message']],tags=('error',) if r['level']=='ERROR' else ())

    def request_close(self):
        action=self.service.settings.data.get('close_action','ask')
        if action=='exit':
            self.quit();return
        if action=='background':
            self.hide();return
        existing=getattr(self,'close_dialog',None)
        if existing is not None and existing.winfo_exists():
            existing.lift();return
        window=tk.Toplevel(self.root);self.close_dialog=window
        window.title('프로그램 닫기');window.geometry('430x205');window.resizable(False,False)
        window.transient(self.root)
        body=ttk.Frame(window,padding=20);body.pack(fill='both',expand=True)
        ttk.Label(body,text='프로그램을 어떻게 닫을까요?',font=('맑은 고딕',12,'bold')).pack(anchor='w')
        ttk.Label(body,text='백그라운드에서는 창을 숨기고 예약 수집을 계속합니다.\n프로그램 종료를 선택하면 예약 수집도 중지됩니다.',wraplength=390).pack(anchor='w',pady=10)
        buttons=ttk.Frame(body);buttons.pack(fill='x',pady=(0,10))
        remember=tk.BooleanVar(value=False)
        def choose(selected):
            if selected=='exit' and self.busy:
                messagebox.showinfo('작업 중','진행 중인 작업이 완료된 후 종료해 주세요.',parent=window);return
            if remember.get():
                try:
                    settings=self.service.settings
                    with settings.lock:
                        data=dict(settings.data);data['close_action']=selected
                        atomic_json(settings.path,data);settings.data=data
                    self.close_action_var.set(next(label for label,value in CLOSE_ACTIONS.items() if value==selected))
                except Exception as e:
                    messagebox.showerror('설정 저장 실패',self.service.safe_error(e),parent=window);return
            window.destroy()
            self.quit() if selected=='exit' else self.hide()
        ttk.Button(buttons,text='프로그램 종료',command=lambda:choose('exit')).pack(side='left',expand=True,fill='x',padx=(0,5))
        ttk.Button(buttons,text='백그라운드로',style='Accent.TButton',command=lambda:choose('background')).pack(side='left',expand=True,fill='x',padx=(5,0))
        ttk.Checkbutton(body,text='이 설정을 기억합니다',variable=remember).pack(anchor='w')
        window.grab_set()

    def hide(self):
        for inbox in self.inboxes.values():inbox.save(quiet=True)
        self.root.withdraw()

    def quit(self):
        if self.busy:
            messagebox.showinfo('작업 중','전송 중인 작업을 완료한 뒤 종료해 주세요.')
            return
        for inbox in self.inboxes.values():inbox.save(quiet=True)
        self.root.destroy()

    def tick(self):
        # A failed UI refresh must not stop completion processing and scheduling.
        try:
            self._tick()
        except Exception as e:
            self.status.set('화면 갱신 오류 · 작업 관리에서 확인하세요.')
            self.service.log('화면 갱신 오류: '+self.service.safe_error(e),'ERROR')
        finally:
            self.root.after(1000,self.tick)

    def _tick(self):
        import time
        try:
            while True:
                kind,payload=self.q.get_nowait()
                if kind=='progress':
                    self.status.set(payload)
                    if self.notebook.select()==str(self.log_tab):self.refresh_logs()
                elif kind=='done':
                    label,result,done,quiet=payload
                    self.busy=False
                    self.active_task=''
                    self.task_status.set('대기 중')
                    self.progress.stop()
                    self.service.log(label+' 완료')
                    self.status.set(label+' 완료')
                    self.refresh()
                    if done and not quiet:
                        done(result)
                elif kind=='error':
                    label,error,quiet=payload
                    self.busy=False
                    self.active_task=''
                    self.task_status.set('대기 중')
                    self.progress.stop()
                    self.service.log(label+' 실패: '+error,'ERROR')
                    self.status.set(label+' 실패: '+error)
                    self.refresh()
                    if not quiet:
                        messagebox.showerror(label+' 실패',error)
        except queue.Empty:
            pass
        show=self.home/'show.request'
        if show.exists():
            try:
                show.unlink()
            except OSError:
                pass
            self.root.deiconify()
            self.root.lift()
        if not self.busy and self.pending_collection is not None:
            label,work,done=self.pending_collection
            self.pending_collection=None
            self.run(label,work,done)
        if not self.busy and self.pending_collection is None and time.monotonic()>=self.next_auto:
            channels=self.service.due_channels()
            cs_channels=cs_due_channels(self.service)
            if channels or cs_channels:
                self.next_auto=time.monotonic()+15*60
                def scheduled_work():
                    if channels:self.service.collect(channels=channels,scheduled=True,auto_export=False)
                    if cs_channels:collect_cs(self.service,channels=cs_channels,scheduled=True)
                self.run('예약 주문·CS 수집',scheduled_work,quiet=True)
