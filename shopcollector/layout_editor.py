from __future__ import annotations

import tkinter as tk
import json
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

from .core import atomic_json
from .export_layout import column_value, default_layout, field_catalog, order_values, validate_layout


class LayoutEditor:
    def __init__(self,app):
        self.app=app
        self.records=app.service.db.orders()[:500]
        self.catalog=field_catalog(self.records)
        self.columns=validate_layout(app.service.settings.data.get('order_export_layout'))
        for column in self.columns:
            for key in (column['key'],column.get('second_key')):
                if key is not None:self.catalog.setdefault(key,'원본 '+key[4:])
        self.editing_index=None
        self.window=tk.Toplevel(app.root)
        self.window.title('주문 엑셀 양식 설정');self.window.geometry('1120x760');self.window.minsize(920,650)
        self.window.transient(app.root)
        body=ttk.Frame(self.window,padding=18);body.pack(fill='both',expand=True)
        body.columnconfigure(0,weight=1);body.rowconfigure(2,weight=1)
        ttk.Label(body,text='주문 엑셀 양식 설정',font=('맑은 고딕',15,'bold')).grid(row=0,column=0,sticky='w')
        ttk.Label(body,text='왼쪽에서 항목을 추가하고 오른쪽에서 출력 헤더 이름과 순서를 수정하세요. 저장한 양식은 이후 주문 엑셀 다운로드에 적용됩니다.',wraplength=1060).grid(row=1,column=0,sticky='w',pady=8)
        panes=ttk.Panedwindow(body,orient='horizontal',height=300);panes.grid(row=2,column=0,sticky='nsew')
        left=ttk.Frame(panes,padding=6);right=ttk.Frame(panes,padding=6);panes.add(left,weight=1);panes.add(right,weight=2)
        ttk.Label(left,text='사용 가능한 정보 · 검색').pack(anchor='w')
        self.search=tk.StringVar();self.search.trace_add('write',lambda *_:self.filter_fields())
        ttk.Entry(left,textvariable=self.search).pack(fill='x',pady=6)
        self.available=self.table(left,('name',),('정보 항목',),(340,))
        self.available.bind('<Double-1>',lambda _:self.add())
        ttk.Button(left,text='선택 항목 추가 →',command=self.add).pack(fill='x',pady=6)
        ttk.Label(left,text='원본 항목은 최근 수집 주문 최대 500건에서 찾습니다.\n쇼핑몰마다 제공 정보가 다르며 없는 값은 공란입니다.',wraplength=360).pack(anchor='w')
        right.columnconfigure(0,weight=1);right.rowconfigure(1,weight=1)
        ttk.Label(right,text='출력할 열 · 헤더를 더블클릭하면 이름 입력란으로 이동합니다.').grid(row=0,column=0,sticky='w',pady=(0,6))
        selected_frame=ttk.Frame(right);selected_frame.grid(row=1,column=0,sticky='nsew')
        self.selected=self.table(selected_frame,('header','source'),('엑셀 헤더 이름','연결할 정보'),(230,340),height=4)
        self.selected.bind('<<TreeviewSelect>>',self.select)
        self.selected.bind('<Double-1>',self.focus_header)
        bar=ttk.Frame(right);bar.grid(row=2,column=0,sticky='ew',pady=6)
        for title,command in [('↑ 위로',lambda:self.move(-1)),('↓ 아래로',lambda:self.move(1)),('삭제',self.remove)]:
            ttk.Button(bar,text=title,command=command).pack(side='left',padx=(0,5))
        edit=ttk.Frame(right);edit.grid(row=3,column=0,sticky='ew')
        ttk.Label(edit,text='헤더 이름 직접 입력').pack(side='left',padx=(0,6))
        self.header=tk.StringVar();self.header.trace_add('write',self.header_changed)
        self.header_entry=ttk.Entry(edit,textvariable=self.header)
        self.header_entry.pack(side='left',fill='x',expand=True)
        ttk.Button(edit,text='헤더 이름 적용',command=self.rename).pack(side='left',padx=6)
        combine=ttk.LabelFrame(right,text='두 정보를 공백 한 칸으로 조합',padding=6);combine.grid(row=4,column=0,sticky='ew',pady=(8,0))
        self.first=tk.StringVar();self.second=tk.StringVar()
        labels=list(self.catalog.values())
        for row,(label,var) in enumerate((('정보 1',self.first),('정보 2',self.second))):
            ttk.Label(combine,text=label).grid(row=row,column=0,sticky='w')
            ttk.Combobox(combine,textvariable=var,values=labels,state='readonly',width=35).grid(row=row,column=1,sticky='ew',padx=5,pady=2)
            ttk.Button(combine,text='← 왼쪽 선택 사용',command=lambda v=var:self.use_available(v)).grid(row=row,column=2)
        combine.columnconfigure(1,weight=1)
        actions=ttk.Frame(combine);actions.grid(row=2,column=0,columnspan=3,sticky='e',pady=(4,0))
        ttk.Button(actions,text='선택 열에 조합 적용',command=self.combine).pack(side='left')
        ttk.Button(actions,text='조합 열 추가',command=lambda:self.combine(add=True)).pack(side='left',padx=4)
        ttk.Label(body,text='미리보기 · 현재 목록 첫 3건 / 저장할 설정 기준',font=('맑은 고딕',10,'bold')).grid(row=3,column=0,sticky='w',pady=(12,4))
        preview_frame=ttk.Frame(body);preview_frame.grid(row=4,column=0,sticky='ew')
        self.preview=self.table(preview_frame,('empty',),('미리보기',),(100,),height=3)
        self.notice=tk.StringVar()
        ttk.Label(body,textvariable=self.notice,wraplength=1060,foreground='#8a5300').grid(row=5,column=0,sticky='w',pady=6)
        buttons=ttk.Frame(body);buttons.grid(row=6,column=0,sticky='ew')
        ttk.Button(buttons,text='플레이오토 기본 양식 복원',command=self.restore).pack(side='left')
        ttk.Button(buttons,text='닫기',command=self.window.destroy).pack(side='right')
        ttk.Button(buttons,text='양식 저장',style='Accent.TButton',command=self.save).pack(side='right',padx=8)
        self.filter_fields();self.refresh()

    @staticmethod
    def table(parent,columns,headings,widths,height=10):
        frame=ttk.Frame(parent);frame.pack(fill='both',expand=True)
        tree=ttk.Treeview(frame,columns=columns,show='headings',height=height,selectmode='browse')
        y=ttk.Scrollbar(frame,orient='vertical',command=tree.yview)
        x=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview)
        tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        tree.grid(row=0,column=0,sticky='nsew');y.grid(row=0,column=1,sticky='ns');x.grid(row=1,column=0,sticky='ew')
        frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
        for key,title,width in zip(columns,headings,widths):tree.heading(key,text=title);tree.column(key,width=width,stretch=False)
        return tree

    def filter_fields(self):
        self.available.delete(*self.available.get_children())
        query=self.search.get().casefold()
        for key,name in self.catalog.items():
            if query in (name+' '+key).casefold():self.available.insert('','end',iid=key,values=(name,))

    def index(self):
        selected=self.selected.selection()
        return int(selected[0]) if selected else None

    def select(self,event=None):
        index=self.index()
        self.editing_index=None
        if index is not None:
            self.header.set(self.columns[index]['header'])
            self.first.set(self.catalog[self.columns[index]['key']])
            self.second.set(self.catalog.get(self.columns[index].get('second_key'),''))
        self.editing_index=index

    def focus_header(self,event=None):
        self.header_entry.focus_set();self.header_entry.selection_range(0,'end')

    def header_changed(self,*_):
        index=self.editing_index
        if index is None or index>=len(self.columns):return
        self.columns[index]['header']=self.header.get()
        if self.selected.exists(str(index)):self.selected.set(str(index),'header',self.header.get())
        if str(index) in self.preview['columns']:self.preview.heading(str(index),text=self.header.get())

    def source_label(self,column):
        label=self.catalog[column['key']]
        if 'second_key' in column:label+=' + 공백 + '+self.catalog[column['second_key']]
        return label

    def use_available(self,var):
        selected=self.available.selection()
        if selected:var.set(self.catalog[selected[0]])

    def combine(self,add=False):
        reverse={name:key for key,name in self.catalog.items()}
        first=reverse.get(self.first.get());second=reverse.get(self.second.get())
        if first is None or second is None:
            messagebox.showinfo('정보 조합','조합할 정보 1과 정보 2를 모두 선택해 주세요.',parent=self.window);return
        index=self.index()
        if add:
            header='조합 정보';suffix=2
            while any(c['header']==header for c in self.columns):header=f'조합 정보 {suffix}';suffix+=1
            self.columns.append({'key':first,'second_key':second,'header':header});index=len(self.columns)-1
        elif index is not None:
            self.columns[index].update(key=first,second_key=second)
        else:
            messagebox.showinfo('출력 열 선택','조합을 적용할 출력 열을 선택하거나 조합 열 추가를 눌러 주세요.',parent=self.window);return
        self.refresh(index)

    def refresh(self,index=None):
        self.editing_index=None
        self.selected.delete(*self.selected.get_children())
        for i,column in enumerate(self.columns):
            self.selected.insert('','end',iid=str(i),values=(column['header'],self.source_label(column)))
        if index is not None and self.columns:
            index=min(index,len(self.columns)-1)
            self.selected.selection_set(str(index))
            self.header.set(self.columns[index]['header'])
            self.first.set(self.catalog[self.columns[index]['key']])
            self.second.set(self.catalog.get(self.columns[index].get('second_key'),''))
            self.editing_index=index
        self.preview.delete(*self.preview.get_children())
        self.preview.configure(columns=tuple(str(i) for i in range(len(self.columns))))
        for i,column in enumerate(self.columns):
            self.preview.heading(str(i),text=column['header']);self.preview.column(str(i),width=190,stretch=False)
        settings=self.app.service.settings.data
        for record in self.records[:3]:
            try:amount=Decimal(json.loads(record['data'])['amount']) if settings['amount_mode']=='api' else Decimal(0)
            except InvalidOperation:amount=None
            values=order_values(record,settings.get('nicknames'),amount,int(settings['boxes']))
            self.preview.insert('','end',values=[str(column_value(c,values))[:500] for c in self.columns])
        self.notice.set('플레이오토 기본 양식입니다.' if self.columns==default_layout() else '사용자 지정 양식입니다. 플레이오토 업로드 시 해당 양식의 헤더 연결을 확인하세요. 송장 결과를 다시 올릴 때는 쇼핑몰주문번호·운송장번호와 상품 구분 정보를 유지해 주세요.')

    def add(self):
        selected=self.available.selection()
        if not selected:return
        key=selected[0];name=self.catalog[key]
        headers={column['header'] for column in self.columns};suffix=2;base=name
        while name in headers:name=f'{base} {suffix}';suffix+=1
        self.columns.append({'key':key,'header':name});self.refresh(len(self.columns)-1)

    def remove(self):
        index=self.index()
        if index is None:return
        if len(self.columns)==1:
            messagebox.showinfo('출력 열','최소 1개 열이 필요합니다.',parent=self.window);return
        self.columns.pop(index);self.refresh(index)

    def move(self,offset):
        index=self.index()
        if index is None or not 0<=index+offset<len(self.columns):return
        self.columns[index],self.columns[index+offset]=self.columns[index+offset],self.columns[index]
        self.refresh(index+offset)

    def rename(self):
        index=self.index()
        if index is None:return
        changed=[dict(c) for c in self.columns];changed[index]['header']=self.header.get()
        try:self.columns=validate_layout(changed)
        except ValueError as e:
            messagebox.showerror('헤더 이름',str(e),parent=self.window);return
        self.refresh(index)

    def restore(self):
        self.columns=default_layout();self.refresh(0)

    def save(self):
        if self.app.busy:
            messagebox.showinfo('작업 중','현재 작업 완료 후 양식을 저장해 주세요.',parent=self.window);return
        # Apply an edited entry even if the user did not click the rename button.
        index=self.index();columns=[dict(c) for c in self.columns]
        if index is not None:columns[index]['header']=self.header.get()
        try:
            columns=validate_layout(columns)
            settings=self.app.service.settings
            with settings.lock:
                data=dict(settings.data);data['order_export_layout']=columns
                atomic_json(settings.path,data);settings.data=data
        except Exception as e:
            messagebox.showerror('양식 저장 실패',self.app.service.safe_error(e),parent=self.window);return
        self.app.status.set(f'주문 엑셀 양식 {len(columns)}개 열 저장 완료 · 이후 다운로드부터 적용됩니다.')
        self.window.destroy()
