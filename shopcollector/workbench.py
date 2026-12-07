"""Order UX: select a queue, select rows, then apply the next fulfilment action."""
from __future__ import annotations

from datetime import timedelta, date
from decimal import Decimal, InvalidOperation
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .core import CHANNELS, now
from .workflow import Workflow, STAGES


class OrderWorkbench:
    QUEUES = {'all':None, 'new':{'new'}, 'outbound':{'waiting','hold','invoice'},
              'delivery':{'complete','shipping','attention'}}

    def __init__(self, app, tabs):
        self.app=app
        self.workflow=Workflow(app.service)
        self.views={}
        self.rows=[]
        for key,tab in tabs.items():self.make_view(key,tab)

    def make_view(self,key,tab):
        v={'keyword':tk.StringVar(), 'channel':tk.StringVar(value='전체 쇼핑몰'),
           'field':tk.StringVar(value='전체'), 'start':tk.StringVar(), 'end':tk.StringVar(),
           'stage':'all', 'cards':{}, 'buttons':[], 'summary':tk.StringVar(),
           'selection':tk.StringVar(value='선택 0건'), 'detail':None, 'query':None}
        self.views[key]=v
        side=tk.Frame(tab,bg='#f2f3f5',width=244,highlightbackground='#c9d0d7',highlightthickness=1)
        side.pack(side='left',fill='y',padx=(10,8),pady=10);side.pack_propagate(False)
        collect=tk.Frame(side,bg='#064398');collect.pack(fill='x')
        for label,cmd in [('↧  주문수집',self.app.collect),('↻  주문동기화',lambda k=key:self.sync(k))]:
            tk.Button(collect,text=label,command=cmd,bg='#064398',fg='white',activebackground='#005bc8',activeforeground='white',relief='flat',pady=18).pack(side='left',fill='x',expand=True)
        tk.Label(side,text='검색',bg='white',fg='#064398',pady=12).pack(fill='x',pady=(4,12))
        entry=ttk.Entry(side,textvariable=v['keyword']);entry.pack(fill='x',padx=10,ipady=5)
        entry.bind('<Return>',lambda e:self.search(key))
        ttk.Combobox(side,textvariable=v['field'],values=['전체','주문번호','수령자','상품명','운송장번호'],state='readonly').pack(fill='x',padx=10,pady=8)
        line=tk.Frame(side,bg='#f2f3f5');line.pack(fill='x',padx=10,pady=4)
        for label,fn,bg,fg in [('검색',lambda:self.search(key),'#333333','white'),('초기화',lambda:self.reset(key),'#cfcfcf','#555555')]:
            tk.Button(line,text=label,command=fn,bg=bg,fg=fg,relief='flat',pady=9).pack(side='left',fill='x',expand=True,padx=2)
        self.side_label(side,'날짜검색 · 마지막 갱신일')
        dates=tk.Frame(side,bg='#f2f3f5');dates.pack(fill='x',padx=10)
        ttk.Entry(dates,textvariable=v['start'],width=12).pack(side='left',fill='x',expand=True)
        tk.Label(dates,text='~',bg='#f2f3f5').pack(side='left')
        ttk.Entry(dates,textvariable=v['end'],width=12).pack(side='left',fill='x',expand=True)
        quick=tk.Frame(side,bg='#f2f3f5');quick.pack(fill='x',padx=10,pady=5)
        for label,days in [('오늘',0),('1주',7),('1개월',30),('전체',None)]:
            ttk.Button(quick,text=label,width=4,command=lambda d=days:self.period(key,d)).pack(side='left',fill='x',expand=True)
        self.side_label(side,'상세검색')
        ttk.Combobox(side,textvariable=v['channel'],values=['전체 쇼핑몰']+list(CHANNELS.values()),state='readonly').pack(fill='x',padx=10,pady=4)
        tk.Label(side,text='검색 조건을 지정한 뒤 검색을 누르세요.\n상태별 숫자를 누르면 목록이 전환됩니다.',bg='#f2f3f5',fg='#7c8996',justify='left',wraplength=220).pack(anchor='w',padx=12,pady=18)
        tk.Label(side,text='작업 순서',bg='#f2f3f5',fg='#89939d').pack(anchor='w',padx=12,pady=(10,8))
        for label,target in [('1  신규주문 · 출고지시','new'),('2  출고관리 · 송장입력','outbound'),('3  배송관리 · 운송장전송','delivery')]:
            ttk.Button(side,text=label,command=lambda t=target:self.open(t)).pack(fill='x',padx=10,pady=3)
        body=ttk.Frame(tab,padding=(2,10,10,6));body.pack(side='left',fill='both',expand=True)
        status=tk.Frame(body,bg='white',highlightbackground='#d4dbe2',highlightthickness=1);status.pack(fill='x')
        stages={'all':['all','new','waiting','invoice','complete','shipping','attention'],
                'new':['all','new','attention'], 'outbound':['all','waiting','hold','invoice','attention'],
                'delivery':['all','complete','shipping','attention']}[key]
        for stage in stages:
            button=tk.Button(status,text='',command=lambda s=stage:self.stage(key,s),bg='white',fg='#405061',relief='flat',pady=10,font=('맑은 고딕',10),anchor='w',padx=16)
            button.pack(side='left',fill='x',expand=True,padx=2,pady=6);v['cards'][stage]=button
        instructions={'all':'전체 주문의 작업 상태를 확인합니다. 상태별 작업은 신규주문 · 출고관리 · 배송관리에서 진행하세요.',
                      'new':'주문 선택 → 출고지시 → 출고관리로 이동합니다. 출고지시는 내부 작업 상태만 변경합니다.',
                      'outbound':'출고대기 → 주문 엑셀 다운로드 → 플레이오토에서 송장 출력 → 배송정보 업로드 → 출고완료',
                      'delivery':'출고완료 주문 선택 → 운송장 전송 → 쇼핑몰 반영 확인. 전송 결과는 작업 관리에서 확인하세요.'}
        ttk.Label(body,text=instructions[key],foreground='#697b8d',wraplength=1000).pack(anchor='w',pady=(10,8))
        bar=ttk.Frame(body);bar.pack(fill='x',pady=(0,6))
        ttk.Label(bar,textvariable=v['selection'],foreground='#005bc8').pack(side='left',padx=(0,16))
        actions={'all':[('신규주문으로',lambda:self.open('new'),None),('출고관리로',lambda:self.open('outbound'),None),('배송관리로',lambda:self.open('delivery'),None)],
                 'new':[('출고지시',lambda:self.transition(key,'dispatch'),{'new'})],
                 'outbound':[('주문 엑셀 다운로드',lambda:self.export(key),{'waiting'}),
                             ('배송정보 업로드',self.upload,None),('출고완료',lambda:self.transition(key,'complete'),{'invoice'}),
                             ('출고보류',lambda:self.transition(key,'hold'),{'waiting'}),('보류 해제',lambda:self.transition(key,'release'),{'hold'})],
                 'delivery':[('운송장 전송',lambda:self.send(key),{'complete'}),('전송 반영 재확인',self.reconcile,None)]}[key]
        for index,(label,fn,allowed) in enumerate(actions):
            button=ttk.Button(bar,text=label,command=fn,style='Accent.TButton' if index==0 else 'TButton')
            button.pack(side='left',padx=(0,5));v['buttons'].append((button,allowed))
        if key=='new':
            button=ttk.Button(bar,text='엑셀 주문 가져오기',command=self.app.import_manual_orders)
            button.pack(side='left',padx=5);v['buttons'].append((button,None))
        ttk.Button(bar,text='새로고침',command=self.app.refresh).pack(side='right')
        if key=='outbound':
            more=ttk.Frame(body);more.pack(fill='x',pady=(0,4))
            ttk.Button(more,text='출력 폴더 열기',command=self.app.open_output).pack(side='left')
            reexport=ttk.Button(more,text='선택 주문 엑셀 다시 출력',command=lambda:self.export(key,True))
            reexport.pack(side='left',padx=5);v['buttons'].append((reexport,{'waiting'}))
            undo=ttk.Button(more,text='출고지시 취소',command=lambda:self.transition(key,'undo'))
            undo.pack(side='left');v['buttons'].append((undo,{'waiting'}))
        panes=ttk.Panedwindow(body,orient='vertical');panes.pack(fill='both',expand=True)
        grid=ttk.Frame(panes);panes.add(grid,weight=5)
        tree=self.app.table(grid,['✓','작업 상태','엑셀 출력','쇼핑몰(계정)','쇼핑몰 주문번호','수령자','상품명 / 옵션','수량','운송장번호','출고가능여부','쇼핑몰 상태','마지막 갱신'],[36,95,85,165,175,85,280,50,150,230,130,170])
        v['tree']=tree;tree.column('0',width=36,minwidth=36,stretch=False)
        tree.heading('0',text='□',command=lambda:self.select_all(key))
        tree.bind('<Button-1>',lambda e:self.click_check(key,e))
        tree.bind('<<TreeviewSelect>>',lambda e:self.selection_changed(key))
        tree.bind('<Control-a>',lambda e:self.select_all(key))
        detailbox=ttk.Frame(panes,padding=10);panes.add(detailbox,weight=1)
        ttk.Label(detailbox,text='선택 주문 상세',foreground='#064398').pack(anchor='w')
        detail=tk.Text(detailbox,height=5,wrap='word',relief='flat',bg='#f5f7fa',fg='#46566b',font=('맑은 고딕',9),padx=10,pady=6)
        detail.pack(fill='both',expand=True,pady=(5,0));detail.insert('1.0','주문을 선택하면 상품·수령지·출고 불가 사유를 확인할 수 있습니다.');detail.configure(state='disabled');v['detail']=detail
        ttk.Label(body,textvariable=v['summary'],foreground='#2468ba').pack(anchor='w',pady=(5,0))

    @staticmethod
    def side_label(parent,text):
        tk.Label(parent,text=text,bg='#f2f3f5',fg='#89939d',anchor='w').pack(fill='x',padx=10,pady=(22,8))

    def open(self,key):
        self.app.notebook.select(self.app.order_tabs[key])

    def search(self,key):
        v=self.views[key]
        try:
            start=date.fromisoformat(v['start'].get()) if v['start'].get().strip() else None
            end=date.fromisoformat(v['end'].get()) if v['end'].get().strip() else None
            if start and end and start>end:raise ValueError()
        except ValueError:
            messagebox.showerror('검색 기간','날짜를 YYYY-MM-DD 형식으로 입력하고 시작일과 종료일을 확인해 주세요.');return
        v['query']=(v['keyword'].get().strip().casefold(),v['field'].get(),v['channel'].get(),start,end)
        self.refresh_view(key)

    def period(self,key,days):
        v=self.views[key]
        v['start'].set(str(now().date()-timedelta(days=days)) if days is not None else '')
        v['end'].set(str(now().date()) if days is not None else '')
        self.search(key)

    def reset(self,key):
        v=self.views[key]
        for field in ('keyword','start','end'):v[field].set('')
        v['channel'].set('전체 쇼핑몰');v['field'].set('전체');v['stage']='all';self.search(key)

    def stage(self,key,stage):
        self.views[key]['stage']=stage;self.refresh_view(key)

    def filtered(self,key):
        v=self.views[key];queue=self.QUEUES[key]
        rows=[r for r in self.rows if queue is None or r['queue']==key]
        if v['query']:
            keyword,field,channel,start,end=v['query']
            filtered=[]
            for r in rows:
                o=r['order']
                if channel not in ('전체 쇼핑몰',CHANNELS[o.channel]):continue
                updated=date.fromisoformat(r['updated'][:10])
                if start and updated<start or end and updated>end:continue
                values={'주문번호':o.order_id+' '+o.item_id,'수령자':o.receiver,'상품명':o.product+' '+o.option,'운송장번호':r['tracking']}
                haystack=values.get(field,' '.join(values.values())+' '+CHANNELS[o.channel]+' '+o.buyer)
                if keyword and keyword not in haystack.casefold():continue
                filtered.append(r)
            rows=filtered
        return rows

    def refresh(self):
        self.rows=self.workflow.rows()
        for key in self.views:self.refresh_view(key)

    def refresh_view(self,key):
        v=self.views[key];tree=v['tree'];selected=tree.selection()
        rows=self.filtered(key)
        for stage,button in v['cards'].items():
            count=len(rows) if stage=='all' else sum(r['stage']==stage for r in rows)
            button.configure(text=('전체' if stage=='all' else STAGES[stage])+f'   {count:,}',
                             bg='#edf5ff' if stage==v['stage'] else 'white',fg='#005bc8' if stage==v['stage'] else '#405061')
        visible=[r for r in rows if v['stage']=='all' or r['stage']==v['stage']]
        tree.delete(*tree.get_children())
        for index,r in enumerate(visible):
            o=r['order'];tags=('error',) if r['stage']=='attention' else ('stripe',) if index%2 else ()
            tree.insert('','end',iid=str(r['id']),values=['□',STAGES[r['stage']],'출력완료' if r['exported'] else '미출력',CHANNELS[o.channel],o.order_id,o.receiver,o.product+' / '+o.option,o.quantity,r['tracking'],'불가: '+' · '.join(r['problems']) if r['problems'] else '배송 처리됨' if r['stage']=='shipping' else '보류' if r['stage']=='hold' else '가능',o.status,r['updated'][:19].replace('T',' ')],tags=tags)
        tree.selection_set([i for i in selected if tree.exists(i)])
        amount=Decimal(0)
        for r in visible:
            try:amount+=Decimal(r['order'].amount)
            except (InvalidOperation,TypeError):pass
        v['summary'].set(f"조회 {len(visible):,}건 / 검색 결과 {len(rows):,}건    |    수량 {sum(r['order'].quantity for r in visible):,}개    |    주문금액 {amount:,.0f}원")
        self.selection_changed(key)
        self.app.update_empty_tables()

    def selected(self,key):
        ids={int(i) for i in self.views[key]['tree'].selection()}
        return [r for r in self.rows if r['id'] in ids]

    def selection_changed(self,key):
        v=self.views[key];tree=v['tree'];rows=self.selected(key);selected=tree.selection()
        for item in tree.get_children():tree.set(item,'0','☑' if item in selected else '□')
        tree.heading('0',text='☑' if selected and len(selected)==len(tree.get_children()) else '□')
        v['selection'].set(f'선택 {len(rows):,}건')
        for button,allowed in v['buttons']:
            enabled=not self.app.busy and (allowed is None or bool(rows) and all(r['stage'] in allowed for r in rows))
            if button.cget('text')=='주문 엑셀 다운로드' and any(r['exported'] for r in rows):enabled=False
            if button.cget('text')=='선택 주문 엑셀 다시 출력' and any(not r['exported'] for r in rows):enabled=False
            button.configure(state='normal' if enabled else 'disabled')
        if rows:
            r=rows[0];o=r['order']
            text=f"{o.order_id}  |  {CHANNELS[o.channel]}  |  {STAGES[r['stage']]}"+(f'  ·  외 {len(rows)-1}건 선택' if len(rows)>1 else '')
            text+=f"\n상품: {o.product} / {o.option}  ·  {o.quantity}개\n수령자: {o.receiver}  |  {o.phone}  |  [{o.postcode}] {o.address}\n배송메모: {o.memo or '-'}  |  운송장: {r['tracking'] or '미입력'}\n확인사항: {' · '.join(r['problems']) or '없음'}"
            shipment=self.app.service.db.shipment(r['id'])
            if shipment:text+='\n전송 결과: '+shipment['message']
        else:text='주문을 선택하면 상품·수령지·출고 불가 사유를 확인할 수 있습니다.'
        v['detail'].configure(state='normal');v['detail'].delete('1.0','end');v['detail'].insert('1.0',text);v['detail'].configure(state='disabled')

    def click_check(self,key,event):
        tree=self.views[key]['tree']
        if tree.identify_region(event.x,event.y)=='cell' and tree.identify_column(event.x)=='#1':
            item=tree.identify_row(event.y)
            if item:
                if item in tree.selection():tree.selection_remove(item)
                else:tree.selection_add(item)
                return 'break'

    def select_all(self,key):
        tree=self.views[key]['tree'];items=tree.get_children()
        if len(tree.selection())==len(items):tree.selection_remove(*items)
        else:tree.selection_set(items)
        return 'break'

    def transition(self,key,action):
        if self.app.busy:return
        selected_ids=[r['id'] for r in self.selected(key)]
        try:
            count=self.workflow.transition(selected_ids,action)
        except Exception as e:messagebox.showerror('작업 불가',self.app.service.safe_error(e));return
        self.app.refresh()
        target='outbound' if action=='dispatch' else 'delivery' if action=='complete' else key
        self.stage(target,{'dispatch':'waiting','complete':'complete','hold':'hold','release':'waiting','undo':'all'}[action])
        self.open(target)
        tree=self.views[target]['tree'];tree.selection_set([str(i) for i in selected_ids if tree.exists(str(i))])
        if tree.selection():tree.see(tree.selection()[0])
        self.app.status.set(f"{ {'dispatch':'출고지시','hold':'출고보류','release':'보류 해제','complete':'출고완료','undo':'출고지시 취소'}[action]} {count}건 완료")

    def export(self,key,reexport=False):
        ids=[r['id'] for r in self.selected(key)]
        if not ids:messagebox.showinfo('주문 선택','엑셀로 출력할 출고대기 주문을 선택해 주세요.');return
        if reexport and not messagebox.askyesno('엑셀 다시 출력',f'선택 {len(ids)}건을 다시 출력합니다. 플레이오토에 이미 업로드한 주문인지 확인해 주세요. 계속할까요?'):return
        self.app.run('주문 엑셀 다운로드',lambda:self.workflow.export(ids,reexport),self.app.export_done)

    def sync(self,key):
        ids=[r['id'] for r in self.selected(key)] or None
        channel=self.views[key]['channel'].get()
        channels=[c for c,label in CHANNELS.items() if label==channel] or None
        self.app.run('주문 동기화',lambda:self.app.service.sync_orders(channels,ids),lambda n:self.app.status.set(f'주문 동기화 {n}건 완료'))

    def reconcile(self):
        self.app.run('운송장 반영 재확인',self.app.service.reconcile,lambda s:self.app.status.set(s))

    def upload(self):
        if self.app.busy:return
        source=filedialog.askopenfilename(title='플레이오토 배송정보 업로드',filetypes=[('Excel 파일','*.xlsx')])
        if source:self.app.run('배송정보 검증',lambda:self.workflow.preview_import(source),self.import_dialog)

    def import_dialog(self,manifest):
        window=tk.Toplevel(self.app.root);window.title('배송정보 업로드 · 검증 결과');window.geometry('1050x570');window.transient(self.app.root)
        body=ttk.Frame(window,padding=14);body.pack(fill='both',expand=True)
        current={r['id']:r for r in self.workflow.rows()}
        eligible=[r for r in manifest['rows'] if r.status=='등록 가능' and current[r.pk]['stage'] in ('waiting','invoice')]
        ttk.Label(body,text=f"{manifest['original']}  |  전체 {len(manifest['rows'])}행 · 입력 가능 {len(eligible)}행",font=('맑은 고딕',11,'bold')).pack(anchor='w')
        ttk.Label(body,text='배송정보 입력은 이 PC에 송장번호를 저장합니다. 출고완료 후 배송관리에서 운송장을 전송하세요.').pack(anchor='w',pady=8)
        tree=self.app.table(body,['시트 / 행','주문번호','운송장번호','검증 결과','내용'],[130,180,150,110,400])
        eligible_ids={id(r) for r in eligible}
        for r in manifest['rows']:
            ok=id(r) in eligible_ids
            tree.insert('','end',values=[f'{r.sheet} / {r.row}',r.alias,r.tracking,'입력 가능' if ok else r.status,r.message if ok or r.status!='등록 가능' else '출고대기 상태가 아닙니다.'],tags=('ok' if ok else 'error',))
        def close():
            self.app.empty_tables=[pair for pair in self.app.empty_tables if pair[0]!=tree]
            window.destroy()
        def accept():
            if self.app.busy:return
            def done(n):
                self.open('outbound');self.stage('outbound','invoice')
                tree=self.views['outbound']['tree']
                tree.selection_set([str(r['id']) for r in self.rows if r['invoice'] and r['invoice']['import_id']==manifest['id'] and tree.exists(str(r['id']))])
                self.app.status.set(f'배송정보 입력 {n}건 완료 · 출고완료 처리해 주세요.')
            self.app.run('배송정보 입력',lambda:self.workflow.accept_import(manifest),done)
            close()
        ttk.Button(body,text=f'입력 가능한 {len(eligible)}건 저장',style='Accent.TButton',command=accept,state='normal' if eligible else 'disabled').pack(side='right',pady=8)
        ttk.Button(body,text='닫기',command=close).pack(side='right',padx=8)
        window.protocol('WM_DELETE_WINDOW',close)

    def send(self,key):
        rows=self.selected(key);ids=[r['id'] for r in rows]
        if not ids:return
        if not messagebox.askyesno('쇼핑몰 운송장 전송',f'선택한 출고완료 주문 {len(ids)}건의 운송장을 쇼핑몰에 전송합니다.\n쇼핑몰 주문이 발송 처리됩니다. 전송할까요?'):return
        def done(results):
            ok=sum(r.status=='등록 완료' for r in results)
            self.app.status.set(f'운송장 전송 결과: 반영 확인 {ok}건 / 대상 {len(results)}건 · 작업 관리에서 결과를 확인하세요.')
            self.stage(key,'all')
            tree=self.views[key]['tree'];tree.selection_set([str(i) for i in ids if tree.exists(str(i))])
        self.app.run('운송장 전송',lambda:self.workflow.send(ids),done)
