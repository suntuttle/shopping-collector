"""Fixed-height workspace tabs; selection changes colour, never geometry."""
import tkinter as tk
from math import cos, sin, pi


class WorkspaceTabs(tk.Canvas):
    HEIGHT = 42

    def __init__(self,parent,notebook):
        super().__init__(parent,height=self.HEIGHT,background='#e9eef4',
                         highlightthickness=0,borderwidth=0,takefocus=True)
        self.notebook=notebook
        self.regions=[]
        self.hover=None
        self.bind('<Configure>',lambda event:self.redraw())
        self.bind('<Button-1>',self.activate)
        self.bind('<Motion>',self.on_hover)
        self.bind('<Leave>',lambda event:self.set_hover(None))
        self.bind('<Left>',lambda event:self.move(-1))
        self.bind('<Right>',lambda event:self.move(1))
        self.bind('<Home>',lambda event:self.choose(0))
        self.bind('<End>',lambda event:self.choose(len(self.notebook.tabs())-1))
        self.bind('<FocusIn>',lambda event:self.redraw())
        self.bind('<FocusOut>',lambda event:self.redraw())

    def geometry_for_tabs(self):
        count=len(self.notebook.tabs())
        home=64
        width=max(1,self.winfo_width()-home-8)/max(1,count)
        return [(home+i*width,5,home+(i+1)*width,self.HEIGHT) for i in range(count)]

    def shape(self,bounds,fill,tag,outline=''):
        x0,y0,x1,y1=bounds
        radius=8
        points=[x0,y1]
        for center,start in ((x0+radius,180),(x1-radius,270)):
            for step in range(13):
                angle=(start+step*7.5)*pi/180
                points.extend((center+radius*cos(angle),y0+radius+radius*sin(angle)))
        points.extend((x1,y1))
        self.create_polygon(*points,fill=fill,outline=outline,width=1,tags=tag)

    def redraw(self):
        self.delete('all')
        self.regions=[]
        tabs=self.notebook.tabs()
        if not tabs:return
        selected=self.notebook.select()
        self.create_line(0,self.HEIGHT-1,self.winfo_width(),self.HEIGHT-1,fill='#d4dde7')
        if self.hover=='home':self.shape((8,5,56,self.HEIGHT-2),'#dce5ef','home')
        self.create_polygon(25,23,32,17,39,23,fill='#63758a',outline='')
        self.create_rectangle(27,23,37,30,fill='#63758a',outline='')
        self.create_rectangle(31,25,34,30,fill='#e9eef4',outline='')
        self.regions.append((0,64,0))
        for index,(tab,bounds) in enumerate(zip(tabs,self.geometry_for_tabs())):
            x0,y0,x1,y1=bounds
            active=tab==selected
            self.shape((x0+2,y0,x1-2,y1),'white' if active else '#dce5ef' if self.hover==index else '#e9eef4',
                       f'tab-{index}',outline='#d4dde7' if active else '')
            if not active and index<len(tabs)-1 and tabs[index+1]!=selected:
                self.create_line(x1,15,x1,31,fill='#cdd7e2')
            self.create_text((x0+x1)/2,(y0+y1)/2,
                             text=self.notebook.tab(tab,'text'),fill='#124d91' if active else '#596a7d',
                             font=('맑은 고딕',9,'bold' if active else 'normal'))
            self.regions.append((x0,x1,index))

    def set_hover(self,index):
        if index!=self.hover:
            self.hover=index;self.redraw()

    def on_hover(self,event):
        self.set_hover('home' if event.x<64 else next((i for x0,x1,i in self.regions if x0<=event.x<x1),None))

    def activate(self,event):
        for x0,x1,index in self.regions:
            if x0<=event.x<x1:
                self.focus_set();self.choose(index);return

    def choose(self,index):
        if 0<=index<len(self.notebook.tabs()):self.notebook.select(index)
        return 'break'

    def move(self,direction):
        tabs=self.notebook.tabs()
        if tabs:self.choose((tabs.index(self.notebook.select())+direction)%len(tabs))
        return 'break'
