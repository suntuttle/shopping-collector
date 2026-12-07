"""Desktop integration checks using isolated data and no marketplace calls."""
import tkinter as tk
import time
import threading

import pytest

from shopcollector.app import App
from shopcollector.cs import Case, save_case, case_rows
from test_ux_workflow import Market, invoice_file


@pytest.fixture(scope='module')
def tk_host():
    try:host=tk.Tk()
    except tk.TclError as e:
        if 'display' in str(e).lower():pytest.skip('Desktop display unavailable')
        raise
    host.withdraw()
    yield host
    host.destroy()


@pytest.fixture
def desktop(tmp_path,tk_host):
    root=tk.Toplevel(tk_host);root.withdraw();errors=[]
    tk_host.report_callback_exception=lambda *args:errors.append(args)
    app=App(root,home=tmp_path)
    api=Market();app.service.factory=lambda c,s:api
    app.service.settings.data['enabled']['naver']=True
    app.service.collect(auto_export=False);app.refresh();root.update()
    yield app,root,api
    app.progress.stop()
    for timer in root.tk.call('after','info'):root.after_cancel(timer)
    root.destroy()
    assert not errors,errors


def test_dispatch_moves_selected_rows_and_enables_next_action(desktop):
    app,root,api=desktop;w=app.workbench
    tree=w.views['new']['tree'];ids=tree.get_children()
    tree.selection_set(ids[:1]);root.update()
    assert not w.views['new']['buttons'][0][0].instate(['disabled'])
    w.transition('new','dispatch');root.update()
    assert app.notebook.select()==str(app.order_tabs['outbound'])
    assert w.views['outbound']['tree'].selection()==ids[:1]
    assert len(w.views['new']['tree'].get_children())==1
    assert not api.sent and not api.prepared


def test_search_and_status_counts_share_filters(desktop):
    app,root,api=desktop;w=app.workbench;view=w.views['new']
    view['keyword'].set('ORDER-1');view['field'].set('주문번호');w.search('new');root.update()
    assert len(view['tree'].get_children())==1
    assert '1' in view['cards']['all'].cget('text')
    w.reset('new');root.update()
    assert len(view['tree'].get_children())==2
    w.select_all('new');root.update()
    assert len(view['tree'].selection())==2
    w.select_all('new');root.update();assert not view['tree'].selection()


def test_inquiry_drafts_autosave_without_changing_marketplace_state(desktop):
    app,root,api=desktop
    for i in (1,2):save_case(app.service.db,Case('naver','product_inquiry',str(i),'product_inquiry',title='문의 '+str(i),content='배송 문의',status='미답변'))
    inbox=app.inboxes['inquiries'];inbox.refresh();root.update()
    items=inbox.tree.get_children();inbox.tree.selection_set(items[:1]);root.update()
    inbox.draft.insert('1.0','테스트 답변 초안');inbox.memo.insert('1.0','담당자 확인 필요')
    inbox.tree.selection_set(items[1:]);root.update()
    inbox.tree.selection_set(items[:1]);root.update()
    assert inbox.draft.get('1.0','end-1c')=='테스트 답변 초안'
    assert inbox.memo.get('1.0','end-1c')=='담당자 확인 필요'
    inbox.set_queue('답변 초안');root.update();assert len(inbox.tree.get_children())==1
    inbox.batch('확인완료');root.update()
    row=next(r for r in case_rows(app.service.db) if r['id']==int(items[0]))
    assert row['local_status']=='확인완료' and row['attention']==1
    assert not api.sent


def test_all_tabs_and_collection_dialogs_render(desktop):
    app,root,api=desktop
    assert len(app.notebook.tabs())==8
    for frame in app.notebook.tabs():app.notebook.select(frame);root.update()
    for kind in ('orders','cs','quick'):
        app.collection_dialog(kind);root.update()
        for window in root.winfo_children():
            if isinstance(window,tk.Toplevel):window.destroy()


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@pytest.mark.parametrize('label,action',[('프로그램 종료','exit'),('백그라운드로','background')])
def test_close_choice_remembers_and_reuses_action(desktop,monkeypatch,label,action):
    from shopcollector.core import Settings
    app,root,api=desktop;calls=[]
    monkeypatch.setattr(app,'quit',lambda:calls.append('exit'))
    monkeypatch.setattr(app,'hide',lambda:calls.append('background'))
    assert not any(isinstance(w,tk.ttk.Button) and w.cget('text') in ('프로그램 종료','백그라운드로') for w in descendants(root))
    app.request_close();root.update();dialog=app.close_dialog
    checkbox=next(w for w in descendants(dialog) if isinstance(w,tk.ttk.Checkbutton))
    assert checkbox.winfo_rooty()+checkbox.winfo_height()<=dialog.winfo_rooty()+dialog.winfo_height()
    next(w for w in descendants(dialog) if isinstance(w,tk.ttk.Checkbutton)).invoke()
    next(w for w in descendants(dialog) if isinstance(w,tk.ttk.Button) and w.cget('text')==label).invoke()
    root.update()
    assert calls==[action]
    assert Settings(app.home).data['close_action']==action
    assert app.close_action_var.get()==label
    app.request_close()
    assert calls==[action,action] and not dialog.winfo_exists()


def test_close_dialog_cancel_and_background_without_remember(desktop):
    from shopcollector.core import Settings
    app,root,api=desktop
    app.request_close();root.update();app.close_dialog.destroy();root.update()
    assert app.service.settings.data['close_action']=='ask'
    app.service.settings.data['schedule']=False
    app.request_close();root.update()
    next(w for w in descendants(app.close_dialog) if isinstance(w,tk.ttk.Button) and w.cget('text')=='백그라운드로').invoke()
    root.update()
    assert root.winfo_exists() and root.state()=='withdrawn'
    assert Settings(app.home).data['close_action']=='ask'


def test_close_dialog_cannot_exit_or_remember_exit_while_busy(desktop,monkeypatch):
    app,root,api=desktop;calls=[]
    monkeypatch.setattr('shopcollector.app.messagebox.showinfo',lambda *a,**k:calls.append(a))
    app.busy=True;app.request_close();root.update()
    next(w for w in descendants(app.close_dialog) if isinstance(w,tk.ttk.Checkbutton)).invoke()
    next(w for w in descendants(app.close_dialog) if isinstance(w,tk.ttk.Button) and w.cget('text')=='프로그램 종료').invoke()
    assert calls and app.close_dialog.winfo_exists()
    assert app.service.settings.data['close_action']=='ask'
    app.busy=False;app.close_dialog.destroy()


def test_workspace_tabs_keep_geometry_when_selected(desktop):
    app,root,api=desktop
    root.deiconify();root.geometry('1180x720');root.update()
    bounds=app.tabbar.geometry_for_tabs()
    content_y=app.notebook.winfo_y()
    for index,tab in enumerate(app.notebook.tabs()):
        x0,y0,x1,y1=bounds[index]
        app.tabbar.event_generate('<Button-1>',x=int((x0+x1)/2),y=int((y0+y1)/2))
        root.update()
        assert app.notebook.select()==tab
        assert app.tabbar.geometry_for_tabs()==bounds
        assert app.tabbar.winfo_height()==42
        assert app.notebook.winfo_y()==content_y
        assert app.tabbar.itemcget(f'tab-{index}','fill')=='white'
    app.tabbar.move(1);root.update()
    assert app.notebook.select()==app.notebook.tabs()[0]


def test_quick_collection_waits_for_startup_collection(desktop,monkeypatch):
    app,root,api=desktop
    app.enabled_vars['naver'].set(True)
    release=threading.Event();calls=[];popups=[]
    monkeypatch.setattr('shopcollector.app.messagebox.showinfo',lambda *a,**k:popups.append(a))
    monkeypatch.setattr(app.service,'collect',lambda **k:calls.append('orders'))
    monkeypatch.setattr(app.service,'sync_orders',lambda *a:calls.append('sync'))
    monkeypatch.setattr('shopcollector.app.collect_cs',lambda *a,**k:calls.append('cs'))
    app.run('예약 주문·CS 수집',lambda:release.wait(10),quiet=True)
    try:
        app.collection_dialog('quick');root.update()
        window=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        next(w for w in descendants(window) if isinstance(w,tk.ttk.Button) and w.cget('text')=='수집 시작').invoke()
        assert app.pending_collection is not None
        assert not popups and not calls
        assert '대기' in app.task_status.get()
        assert app.active_task=='예약 주문·CS 수집'
    finally:
        release.set()
    deadline=time.monotonic()+10
    while (app.busy or app.pending_collection) and time.monotonic()<deadline:
        root.update();time.sleep(.01)
    assert calls==['orders','sync','cs']
    assert not app.busy and app.pending_collection is None
    assert app.task_status.get()=='대기 중'


def test_start_failure_releases_busy_state(desktop,monkeypatch):
    app,root,api=desktop
    def fail(key):raise RuntimeError('render failed')
    monkeypatch.setattr(app.workbench,'selection_changed',fail)
    with pytest.raises(RuntimeError,match='render failed'):
        app.run('테스트 작업',lambda:None)
    assert not app.busy and not app.active_task


def test_tick_reschedules_after_refresh_failure(desktop,monkeypatch):
    app,root,api=desktop
    scheduled=[]
    monkeypatch.setattr(root,'after',lambda delay,fn:scheduled.append((delay,fn)))
    monkeypatch.setattr(app,'refresh',lambda:(_ for _ in ()).throw(RuntimeError('refresh failed')))
    app.busy=True;app.active_task='테스트 작업'
    app.q.put(('done',('테스트 작업',None,None,True)))
    app.tick()
    assert not app.busy and not app.active_task
    assert scheduled==[(1000,app.tick)]


def test_layout_editor_reorders_renames_adds_deletes_and_persists(desktop):
    from shopcollector.core import Settings
    from shopcollector.export_layout import default_layout
    app,root,api=desktop
    app.edit_order_layout();root.update();editor=app.layout_editor
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    save_button=next(w for w in descendants(editor.window) if isinstance(w,tk.ttk.Button) and w.cget('text')=='양식 저장')
    assert save_button.winfo_rooty()+save_button.winfo_height()<=editor.window.winfo_rooty()+editor.window.winfo_height()
    editor.selected.selection_set('1');root.update()
    editor.move(-1);root.update()
    editor.header.set('구매자');editor.rename();root.update()
    editor.available.selection_set('memo');editor.add();root.update()
    assert editor.columns[0]=={'key':'buyer_prefixed','header':'구매자'}
    assert editor.columns[-1]['key']=='memo'
    assert len(editor.preview.get_children())==2
    editor.remove();root.update()
    assert editor.columns[-1]['key']=='boxes'
    expected=[dict(c) for c in editor.columns]
    editor.save();root.update()
    assert Settings(app.home).data['order_export_layout']==expected
    app.edit_order_layout();root.update();editor=app.layout_editor
    assert editor.columns==expected
    editor.restore();root.update();editor.save();root.update()
    assert Settings(app.home).data['order_export_layout']==default_layout()


def test_upload_complete_send_buttons_follow_the_full_workflow(desktop,tmp_path,monkeypatch):
    app,root,api=desktop;w=app.workbench
    ids=[r['id'] for r in w.rows]
    w.workflow.transition(ids,'dispatch');w.workflow.export(ids);app.refresh()
    source=invoice_file(tmp_path/'ui_invoices.xlsx',[(r['order_id'],'6097628354002') for r in w.rows])
    monkeypatch.setattr('shopcollector.workbench.filedialog.askopenfilename',lambda **kwargs:str(source))
    monkeypatch.setattr('shopcollector.workbench.messagebox.askyesno',lambda *args,**kwargs:True)

    def finish():
        deadline=time.monotonic()+10
        while app.busy and time.monotonic()<deadline:
            root.update();time.sleep(.01)
        root.update();assert not app.busy

    w.upload();finish()
    windows=[window for window in root.winfo_children() if isinstance(window,tk.Toplevel)]
    assert len(windows)==1

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    button=next(widget for widget in descendants(windows[0]) if isinstance(widget,tk.ttk.Button) and widget.cget('text').startswith('입력 가능한'))
    button.invoke();finish()
    assert not api.sent
    assert len(w.views['outbound']['tree'].selection())==2
    assert all(r['stage']=='invoice' for r in w.rows)
    w.transition('outbound','complete');root.update()
    assert not api.sent
    assert len(w.views['delivery']['tree'].selection())==2
    w.send('delivery');finish()
    assert len(api.sent)==2
    assert all(r['stage']=='shipping' for r in w.rows)
    assert len(w.views['delivery']['tree'].selection())==2


def test_header_typing_and_combined_column_persist_without_apply(desktop):
    from shopcollector.core import Settings
    app,root,api=desktop
    app.edit_order_layout();root.update();editor=app.layout_editor
    editor.selected.selection_set('0');root.update()
    editor.header.set('내 주문번호')
    editor.selected.selection_set('1');root.update()
    assert editor.columns[0]['header']=='내 주문번호'
    editor.first.set(editor.catalog['nickname']);editor.second.set(editor.catalog['buyer'])
    editor.combine(add=True);root.update()
    editor.header.set('판매처 주문자')
    assert 'second_key' in editor.columns[-1]
    editor.save();root.update()
    columns=Settings(app.home).data['order_export_layout']
    assert columns[0]['header']=='내 주문번호'
    assert columns[-1]=={'key':'nickname','second_key':'buyer','header':'판매처 주문자'}
    app.edit_order_layout();root.update();editor=app.layout_editor
    assert editor.columns==columns
    assert editor.preview.set(editor.preview.get_children()[0],str(len(columns)-1)).endswith(' 테스트')
