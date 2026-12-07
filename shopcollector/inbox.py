"""CS inbox with status queues and a persistent, inline local work area."""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import ttk, messagebox

from .core import CHANNELS, stamp
from .cs import KINDS, case_rows, status_label, update_local, export_cs


class Inbox:
    def __init__(self,app,parent,group):
        self.app=app;self.group=group;self.active=None;self.loading=False;self.cache={}
        self.keyword=tk.StringVar();self.channel=tk.StringVar(value='전체 쇼핑몰')
        self.kind=tk.StringVar(value='전체 유형');self.local=tk.StringVar(value='미확인')
        self.queue='전체';self.cards={};self.query=('', '전체 쇼핑몰','전체 유형')
        self.summary=tk.StringVar();self.selected_label=tk.StringVar(value='선택 0건')
        self.editor_title=tk.StringVar(value='문의 항목을 선택해 주세요.' if group=='inquiries' else '클레임 항목을 선택해 주세요.')
        with app.service.db.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS cs_drafts(case_pk INTEGER PRIMARY KEY,body TEXT NOT NULL,updated TEXT NOT NULL)')
        side=tk.Frame(parent,bg='#f2f3f5',width=244,highlightbackground='#cbd0d5',highlightthickness=1)
        side.pack(side='left',fill='y',padx=(10,8),pady=10);side.pack_propagate(False)
        tk.Button(side,text='↧  문의수집' if group=='inquiries' else '↻  클레임 동기화',command=app.collect_cs,bg='#064398',fg='white',relief='flat',pady=20,font=('맑은 고딕',10,'bold')).pack(fill='x')
        tk.Label(side,text='검색',bg='white',fg='#064398',pady=12).pack(fill='x',pady=(4,12))
        entry=ttk.Entry(side,textvariable=self.keyword);entry.pack(fill='x',padx=10,ipady=5);entry.bind('<Return>',lambda e:self.search())
        ttk.Combobox(side,textvariable=self.channel,values=['전체 쇼핑몰']+list(CHANNELS.values()),state='readonly').pack(fill='x',padx=10,pady=8)
        kinds=[v for k,v in KINDS.items() if ('inquiry' in k)==(group=='inquiries')]
        ttk.Combobox(side,textvariable=self.kind,values=['전체 유형']+kinds,state='readonly').pack(fill='x',padx=10,pady=4)
        line=tk.Frame(side,bg='#f2f3f5');line.pack(fill='x',padx=10,pady=10)
        tk.Button(line,text='검색',command=self.search,bg='#333333',fg='white',relief='flat',pady=9).pack(side='left',expand=True,fill='x')
        tk.Button(line,text='초기화',command=self.reset,bg='#cfcfcf',relief='flat',pady=9).pack(side='left',expand=True,fill='x',padx=(4,0))
        tk.Label(side,text='작업 방법',bg='#f2f3f5',fg='#89939d').pack(anchor='w',padx=12,pady=(24,8))
        help_text=('1  문의수집\n\n2  목록에서 문의 선택\n\n3  하단에서 내용 확인·초안 저장\n\n4  초안을 복사하여 쇼핑몰에서 답변'
                   if group=='inquiries' else '1  클레임 동기화\n\n2  취소·교환·반품 요청 확인\n\n3  하단에서 내부 확인·메모 저장\n\n4  쇼핑몰에서 승인·환불 처리')
        tk.Label(side,text=help_text,bg='#f2f3f5',fg='#697b8c',justify='left',wraplength=218).pack(anchor='w',padx=12,pady=8)
        body=ttk.Frame(parent,padding=(2,10,10,6));body.pack(side='left',fill='both',expand=True)
        cards=tk.Frame(body,bg='white',highlightbackground='#d4dbe2',highlightthickness=1);cards.pack(fill='x')
        for name in (['전체','처리 필요','답변 초안','확인완료'] if group=='inquiries' else ['전체','처리 필요','반품','교환','취소','확인완료']):
            button=tk.Button(cards,text=name,command=lambda n=name:self.set_queue(n),bg='white',fg='#405061',relief='flat',pady=13,padx=16,font=('맑은 고딕',10))
            button.pack(side='left',fill='x',expand=True,padx=2,pady=6);self.cards[name]=button
        bar=ttk.Frame(body);bar.pack(fill='x',pady=10)
        ttk.Label(bar,textvariable=self.selected_label,foreground='#005bc8').pack(side='left',padx=(0,16))
        ttk.Button(bar,text='확인중 (일괄)',command=lambda:self.batch('확인중')).pack(side='left',padx=(0,5))
        ttk.Button(bar,text='확인완료 (일괄)',command=lambda:self.batch('확인완료')).pack(side='left',padx=(0,5))
        ttk.Button(bar,text='엑셀 다운로드',command=self.export).pack(side='left')
        ttk.Button(bar,text='새로고침',command=self.app.refresh).pack(side='right')
        panes=ttk.Panedwindow(body,orient='vertical');panes.pack(fill='both',expand=True)
        grid=ttk.Frame(panes);panes.add(grid,weight=3)
        self.tree=app.table(grid,['✓','쇼핑몰(계정)','문의 유형' if group=='inquiries' else '요청 유형','쇼핑몰 상태','내부 확인','원주문번호','상품 / 제목','마지막 수집'],[36,175,100,125,95,170,300,170])
        self.tree.column('0',width=36,minwidth=36,stretch=False);self.tree.heading('0',text='□',command=self.select_all)
        self.tree.bind('<Button-1>',self.click_check);self.tree.bind('<<TreeviewSelect>>',lambda e:self.selection_changed())
        self.tree.bind('<Control-a>',lambda e:self.select_all())
        bottom=ttk.Frame(panes,padding=(0,6));panes.add(bottom,weight=2)
        bottom.columnconfigure(0,weight=1);bottom.columnconfigure(1,weight=1);bottom.rowconfigure(1,weight=1)
        ttk.Label(bottom,text='문의 / 요청 내용',foreground='#064398').grid(row=0,column=0,sticky='w',pady=5)
        ttk.Label(bottom,textvariable=self.editor_title,foreground='#064398').grid(row=0,column=1,sticky='w',padx=(10,0),pady=5)
        self.content=self.text(bottom,height=10,readonly=True);self.content.grid(row=1,column=0,sticky='nsew')
        editor=ttk.Frame(bottom,padding=(10,0,0,0));editor.grid(row=1,column=1,sticky='nsew')
        if group=='inquiries':
            ttk.Label(editor,text='답변 초안 · 이 PC에 저장 / 쇼핑몰 전송 전',foreground='#697b8d').pack(anchor='w')
            self.draft=self.text(editor,height=4);self.draft.pack(fill='both',expand=True,pady=(4,6))
        else:self.draft=None
        memo_line=ttk.Frame(editor);memo_line.pack(fill='x')
        ttk.Label(memo_line,text='내부 확인').pack(side='left')
        self.local_combo=ttk.Combobox(memo_line,textvariable=self.local,values=['미확인','확인중','확인완료'],state='disabled',width=12)
        self.local_combo.pack(side='left',padx=8)
        ttk.Label(memo_line,text='업무 메모').pack(side='left')
        self.memo=self.text(editor,height=3);self.memo.pack(fill='both',expand=True,pady=5)
        buttons=ttk.Frame(editor);buttons.pack(fill='x')
        self.save_button=ttk.Button(buttons,text='초안 / 내부 메모 저장' if self.draft else '내부 확인 / 메모 저장',style='Accent.TButton',command=self.save,state='disabled');self.save_button.pack(side='right')
        if self.draft:
            self.copy_button=ttk.Button(buttons,text='초안 복사',command=self.copy,state='disabled');self.copy_button.pack(side='right',padx=6)
        note='초안·메모는 선택을 바꿀 때 자동 저장됩니다. 실제 답변 전송·승인·환불은 쇼핑몰에서 처리하세요.'
        ttk.Label(body,text=note,foreground='#697b8d').pack(anchor='w',pady=(5,2))
        ttk.Label(body,textvariable=self.summary,foreground='#2468ba').pack(anchor='w')
        self.enable_editor(False)

    @staticmethod
    def text(parent,height,readonly=False):
        text=tk.Text(parent,height=height,wrap='word',relief='solid',borderwidth=1,bg='white',fg='#435368',font=('맑은 고딕',9),padx=8,pady=6)
        if readonly:text.configure(state='disabled')
        return text

    def enable_editor(self,enabled):
        for widget in (self.memo,self.draft):
            if widget:widget.configure(state='normal' if enabled else 'disabled')
        self.local_combo.configure(state='readonly' if enabled else 'disabled')
        self.save_button.configure(state='normal' if enabled else 'disabled')
        if self.draft:self.copy_button.configure(state='normal' if enabled else 'disabled')

    def search(self):
        self.query=(self.keyword.get().strip(),self.channel.get(),self.kind.get());self.refresh()

    def reset(self):
        self.keyword.set('');self.channel.set('전체 쇼핑몰');self.kind.set('전체 유형');self.queue='전체';self.search()

    def set_queue(self,name):
        self.queue=name;self.refresh()

    def save(self,quiet=False):
        if self.active is None:return
        # Only write when changed; a periodic refresh must not overwrite remote-change resets.
        row=self.cache.get(self.active)
        if not row:return
        memo=self.memo.get('1.0','end-1c');local=self.local.get()
        if (local,memo)!=(row['local_status'],row['memo']):
            update_local(self.app.service.db,self.active,local,memo)
            row['local_status']=local;row['memo']=memo
        if self.draft:
            body=self.draft.get('1.0','end-1c')
            if body!=row.get('draft',''):
                with self.app.service.db.connect() as c:
                    c.execute('INSERT INTO cs_drafts VALUES(?,?,?) ON CONFLICT(case_pk) DO UPDATE SET body=excluded.body,updated=excluded.updated',(self.active,body,stamp()))
                row['draft']=body
        if not quiet:
            self.app.status.set('초안·내부 확인·메모를 저장했습니다.');self.refresh()

    def copy(self):
        if not self.active:return
        self.save(quiet=True)
        self.app.root.clipboard_clear();self.app.root.clipboard_append(self.draft.get('1.0','end-1c'))
        self.app.status.set('답변 초안을 복사했습니다. 쇼핑몰 판매자센터에 붙여넣어 전송하세요.')

    def refresh(self):
        self.save(quiet=True)
        previous=self.tree.selection();self.loading=True
        keyword,channel,kind=self.query
        channel_key=next((c for c,label in CHANNELS.items() if label==channel),None)
        rows=case_rows(self.app.service.db,group=self.group,channel=channel_key,keyword=keyword)
        with self.app.service.db.connect() as c:drafts={r['case_pk']:r['body'] for r in c.execute('SELECT * FROM cs_drafts')}
        for r in rows:r['draft']=drafts.get(r['id'],'');r['case']=json.loads(r['data'])
        if kind!='전체 유형':rows=[r for r in rows if KINDS[r['case']['kind']]==kind]
        predicates={'전체':lambda r:True,'처리 필요':lambda r:bool(r['attention']),
                    '답변 초안':lambda r:bool(r['draft'].strip()),'확인완료':lambda r:r['local_status']=='확인완료',
                    '반품':lambda r:r['case']['kind']=='return','교환':lambda r:r['case']['kind']=='exchange','취소':lambda r:r['case']['kind']=='cancel'}
        for name,button in self.cards.items():
            count=sum(predicates[name](r) for r in rows)
            button.configure(text=f'{name}   {count:,}',bg='#edf5ff' if name==self.queue else 'white',fg='#005bc8' if name==self.queue else '#405061')
        visible=[r for r in rows if predicates[self.queue](r)]
        self.cache={r['id']:r for r in rows}
        self.tree.delete(*self.tree.get_children())
        for index,r in enumerate(visible):
            v=r['case'];self.tree.insert('','end',iid=str(r['id']),values=['□',CHANNELS[v['channel']],KINDS[v['kind']],status_label(v),r['local_status'],v['order_id'],v['product'] or v['title'],r['last_seen'][:19].replace('T',' ')],tags=('error',) if r['attention'] else ('stripe',) if index%2 else ())
        self.tree.selection_set([i for i in previous if self.tree.exists(i)])
        self.summary.set(f'조회 {len(visible):,}건 / 검색 결과 {len(rows):,}건   |   쇼핑몰 상태와 내부 확인 상태는 별도로 관리합니다.')
        self.active=None;self.loading=False;self.selection_changed();self.app.update_empty_tables()

    def selection_changed(self):
        if self.loading:return
        selection=self.tree.selection()
        for item in self.tree.get_children():self.tree.set(item,'0','☑' if item in selection else '□')
        self.tree.heading('0',text='☑' if selection and len(selection)==len(self.tree.get_children()) else '□')
        self.selected_label.set(f'선택 {len(selection):,}건')
        pk=int(selection[0]) if selection else None
        if pk==self.active:return
        self.save(quiet=True);self.active=pk
        row=self.cache.get(pk);self.enable_editor(bool(row))
        for widget in (self.content,self.memo,self.draft):
            if widget:widget.configure(state='normal');widget.delete('1.0','end')
        if row:
            v=row['case'];self.local.set(row['local_status']);self.memo.insert('1.0',row['memo'])
            if self.draft:self.draft.insert('1.0',row['draft'])
            self.editor_title.set(f"{v['remote_id'] or v['case_id']} · {v['customer'] or '고객명 미제공'}")
            fields=[('쇼핑몰',CHANNELS[v['channel']]),('유형',KINDS[v['kind']]),('원주문번호',v['order_id']),('상품',v['product']),('제목',v['title']),('접수일',v['created']),('쇼핑몰 상태',status_label(v)),('문의 / 요청 내용',v['content']),('사유',v['reason']),('기존 답변',v['answer'])]
            if self.group=='claims':fields += [('수량',v.get('quantity')),('연락처',v.get('phone')),('수거 주소',v.get('address')),('수거 송장',v.get('tracking'))]
            self.content.insert('1.0','\n\n'.join(f'{name}: {value or "-"}' for name,value in fields))
        else:
            self.editor_title.set('목록에서 항목을 선택해 주세요.');self.local.set('미확인')
            self.content.insert('1.0','목록에서 문의 또는 클레임을 선택하면 내용을 확인할 수 있습니다.')
        self.content.configure(state='disabled');self.enable_editor(bool(row))

    def select_all(self):
        items=self.tree.get_children()
        if len(self.tree.selection())==len(items):self.tree.selection_remove(*items)
        else:self.tree.selection_set(items)
        return 'break'

    def click_check(self,event):
        if self.tree.identify_region(event.x,event.y)=='cell' and self.tree.identify_column(event.x)=='#1':
            item=self.tree.identify_row(event.y)
            if item:
                if item in self.tree.selection():self.tree.selection_remove(item)
                else:self.tree.selection_add(item)
                return 'break'

    def batch(self,status):
        if self.app.busy:return
        selected=self.tree.selection()
        if not selected:messagebox.showinfo('항목 선택','내부 확인 상태를 변경할 항목을 선택해 주세요.');return
        self.save(quiet=True)
        for item in selected:
            row=self.cache[int(item)];update_local(self.app.service.db,int(item),status,row['memo'])
        self.active=None;self.refresh();self.app.status.set(f'내부 확인 {status} {len(selected)}건 저장')

    def export(self):
        self.save(quiet=True)
        # Export exactly the current queue, including draft/local-status filters.
        ids=[int(item) for item in self.tree.get_children()]
        self.app.run('CS 엑셀 다운로드',lambda:export_cs(self.app.service.db,self.app.service.settings.data['output_dir'],group=self.group,ids=ids),lambda p:self.app.status.set('CS 목록 저장: '+str(p)))
