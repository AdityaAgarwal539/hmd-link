#!/usr/bin/env python3
"""Arch Linux: sudo pacman -S --needed python-gobject gtk4 libadwaita pavucontrol
Run with python main.py. Uses the paired HMD only. No root required.
Close hides the window. Quit stops monitoring. Local data in ~/.local/share/hmd-dialer.
"""
__version__ = "0.0.1"

import os, time, sqlite3, re, subprocess, threading, sys
from pathlib import Path
import gi
from gi.repository import Gio, GLib

PHONE = os.environ.get('HMD_PHONE','').strip().upper()
SERVICE = 'org.pipewire.Telephony'
ROOT = '/org/pipewire/Telephony'
AG, TRANS, CALL = [SERVICE+'.'+x for x in ('AudioGateway1','AudioGatewayTransport1','Call1')]
OM = 'org.freedesktop.DBus.ObjectManager'
def invoke(path, interface, method, args=None, system=False):
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM if system else Gio.BusType.SESSION,None)
    return bus.call_sync('org.bluez' if system else SERVICE,path,interface,method,args,None,
                         Gio.DBusCallFlags.NO_AUTO_START,3500,None).unpack()
def objects(path):
    return invoke(path,OM,'GetManagedObjects')[0]
def snapshot():
    if not PHONE:return None,"offline",[]
    for path, data in objects(ROOT).items():
        if data.get(AG,{}).get('Address','').upper()==PHONE:
            calls = [(p,d[CALL]) for p,d in objects(path).items() if CALL in d]
            calls.sort(key=lambda c:c[1].get('State')!='incoming')
            return path,data.get(TRANS,{}).get('State','unknown'),calls
    return None,'offline',[]
def battery():
    if not PHONE:return None
    for p,d in invoke('/',OM,'GetManagedObjects',system=True)[0].items():
        if d.get('org.bluez.Device1',{}).get('Address','').upper()==PHONE:
            return d.get('org.bluez.Battery1',{}).get('Percentage')
def clean(number):
    number=re.sub(r'[ ()-]','',number)
    if not re.fullmatch(r'\+?[0-9]{1,15}',number):
        raise ValueError('Enter digits with an optional leading +.')
    return number
def action(method,gateway,call,number):
    path,state,calls=snapshot()
    if not path or path!=gateway:
        raise ValueError('Phone reconnected. Try again.')
    if method=='Dial':
        if calls: raise ValueError('A call is already in progress.')
        return invoke(path,AG,'Dial',GLib.Variant('(s)',(clean(number),)))
    if not call or call not in dict(calls):
        raise ValueError('Call has ended.')
    if method=='Activate':
        if state=='idle': invoke(path,TRANS,method)
    elif method in ('Answer','Hangup'):
        invoke(call,CALL,method)
    elif method=='Mute':
        # Mute only the recording stream for this exact phone, never the system mic.
        import json
        links=json.loads(subprocess.check_output(['pactl','-f','json','list','source-outputs'],timeout=3))
        for stream in links:
            if stream['properties'].get('node.name','').startswith('bluez_output.'+PHONE.replace(':','_')+'.'):
                subprocess.run(['pactl','set-source-output-mute',str(stream['index']),'toggle'],check=True,timeout=3)
                return 'Microphone live' if stream['mute'] else 'Microphone muted'
        raise ValueError('Use Sound controls → Recording to mute the call.')
if __name__!='__main__': pass
else:
    gi.require_version('Gtk','4.0')
    gi.require_version('Adw','1')
    from gi.repository import Gtk,Adw
    GLib.set_application_name('HMD Dialer')
    folder=Path.home()/'.local/share/hmd-dialer'
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=sqlite3.connect(folder/'calls.db')
    db.executescript('CREATE TABLE IF NOT EXISTS contacts(number TEXT PRIMARY KEY,name TEXT); CREATE TABLE IF NOT EXISTS calls(number TEXT, kind TEXT, stamp TEXT);')
    app=Adw.Application(application_id='local.hmd.Dialer')
    def button(text,fn,style=None):
        b=Gtk.Button(label=text)
        b.connect('clicked',lambda *_:fn())
        if style: b.add_css_class(style)
        return b
    def box(vertical=True):
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,spacing=8)
    def label(text='',style='body'):
        l=Gtk.Label(label=text,wrap=True)
        l.add_css_class(style)
        return l
    class Dialer:
        def __init__(self):
            self.win=Adw.ApplicationWindow(application=app,title='HMD Dialer',default_width=410,default_height=670)
            self.win.set_hide_on_close(True)
            self.gateway=self.call=self.start=self.alert=None
            self.seen=set()
            self.reading=self.working=False
            self.charge=None
            self.next_check=0
            self.last_num=''
            main=box()
            self.win.set_content(main)
            bar=Adw.HeaderBar()
            main.append(bar)
            bar.pack_start(button('Sound',self.sound))
            bar.pack_end(button('Quit',app.quit))
            self.status=label('Connecting…','dim-label')
            main.append(self.status)
            self.title=label('HMD Touch 4G','title-2')
            self.detail=label()
            main.append(self.title)
            main.append(self.detail)
            self.controls=box(False)
            self.controls.set_homogeneous(True)
            self.controls.set_margin_start(14)
            self.controls.set_margin_end(14)
            main.append(self.controls)
            self.answer=button('Answer',lambda:self.run('Answer'),'suggested-action')
            self.end=button('End',lambda:self.run('Hangup'),'destructive-action')
            self.mute=button('Mute / live',lambda:self.run('Mute'))
            self.audio=button('Transfer',lambda:self.run('Activate'))
            for b in (self.answer,self.end,self.mute,self.audio): self.controls.append(b)
            self.controls.set_visible(False)
            self.message=label('Close to keep listening for calls. Quit to stop.','caption')
            main.append(self.message)
            self.stack=Gtk.Stack(vexpand=True)
            switch=Gtk.StackSwitcher(stack=self.stack,halign=Gtk.Align.CENTER)
            main.append(switch)
            main.append(self.stack)
            self.pages=[]
            for key,title in [('dial','Keypad'),('contacts','Contacts'),('recent','Recents')]:
                page=box()
                for side in ['top','bottom','start','end']: getattr(page,'set_margin_'+side)(16)
                scroll=Gtk.ScrolledWindow(child=page,hscrollbar_policy=Gtk.PolicyType.NEVER)
                self.stack.add_titled(scroll,key,title)
                self.pages.append(page)
            dial,contacts,recent=self.pages
            row=box(False)
            self.number=Gtk.Entry(placeholder_text='Phone number',hexpand=True,xalign=.5)
            self.number.add_css_class('title-2')
            row.append(self.number)
            row.append(button('⌫',lambda:self.number.set_text(self.number.get_text()[:-1])))
            dial.append(row)
            for keys in ('123','456','789','+0⌫'):
                row=box(False)
                row.set_homogeneous(True)
                for k in keys:
                    b=button(k,lambda k=k:self.key(k),'title-2')
                    b.set_size_request(-1,49)
                    row.append(b)
                dial.append(row)
            self.dial=button('Call',lambda:self.run('Dial'),'suggested-action')
            self.dial.set_size_request(-1,48)
            self.dial.set_sensitive(False)
            dial.append(self.dial)
            self.name=Gtk.Entry(placeholder_text='Contact name')
            self.contactnum=Gtk.Entry(placeholder_text='Phone number')
            contacts.append(self.name)
            contacts.append(self.contactnum)
            contacts.append(button('Save contact',self.save))
            self.people=box()
            contacts.append(self.people)
            recent.append(button('Clear local history',lambda:self.edit('DELETE FROM calls',())))
            self.history=box()
            recent.append(self.history)
            self.refresh()
            GLib.timeout_add(750,self.poll)
            self.poll()
        def key(self,k):
            n=self.number.get_text()
            self.number.set_text(n[:-1] if k=='⌫' else n+k)
        def sound(self):
            try: subprocess.Popen(['pavucontrol'])
            except OSError: self.message.set_text('Install pavucontrol to select audio devices.')
            else: self.message.set_text('During a call choose Speaker under Playback and Digital Microphone under Recording.')
        def edit(self,sql,args):
            with db: db.execute(sql,args)
            self.refresh()
        def save(self):
            name=self.name.get_text().strip()
            try: num=clean(self.contactnum.get_text())
            except ValueError as e: return self.message.set_text(str(e))
            if not name: return self.message.set_text('Enter a name.')
            self.edit('INSERT OR REPLACE INTO contacts VALUES (?,?)',(num,name))
            self.message.set_text('Saved locally.')
        def select(self,n):
            self.number.set_text(n)
            self.stack.set_visible_child_name('dial')
        def refresh(self):
            for page in (self.history,self.people):
                while page.get_first_child(): page.remove(page.get_first_child())
            self.names=dict(db.execute('SELECT number,name FROM contacts ORDER BY name COLLATE NOCASE'))
            for n,name in self.names.items():
                row=box(False)
                b=button(name[:22]+'  '+n,lambda n=n:self.select(n))
                b.set_hexpand(True)
                row.append(b)
                row.append(button('Remove',lambda n=n:self.edit('DELETE FROM contacts WHERE number=?',(n,))))
                self.people.append(row)
            for n,kind,date in db.execute('SELECT * FROM calls ORDER BY rowid DESC LIMIT 50'):
                self.history.append(button((self.names.get(n,n) or 'Private')+'  ·  '+kind+'\n'+date,lambda n=n:self.select(n)))
        def run(self,method):
            if self.working:return
            self.working=True
            args=(method,self.gateway,self.call,self.number.get_text())
            if method=='Dial':self.last_num=args[-1]
            def worker():
                try:
                    result=action(*args)
                    msg=result if isinstance(result,str) else method+' requested'
                except Exception as e: msg=str(e)
                GLib.idle_add(self.done,msg)
            threading.Thread(target=worker,daemon=True).start()
        def done(self,msg):
            self.working=False
            self.message.set_text(msg)
            self.poll()
        def poll(self):
            if not self.reading:
                self.reading=True
                def worker():
                    try: data=snapshot()
                    except Exception as e:
                        GLib.idle_add(self.failed,str(e))
                        return
                    if time.monotonic()>self.next_check:
                        try:self.charge=battery()
                        except Exception:self.charge=None
                        self.next_check=time.monotonic()+30
                    GLib.idle_add(self.show,*data)
                threading.Thread(target=worker,daemon=True).start()
            return True
        def failed(self,msg):
            self.reading=False
            self.dial.set_sensitive(False)
            self.controls.set_visible(False)
            self.status.set_text('Telephony unavailable')
            self.message.set_text(msg)
        def show(self,path,transport,calls):
            self.reading=False
            self.gateway=path
            charge='' if self.charge is None else f'  ·  {self.charge}%'
            self.status.set_text(('HMD Touch 4G'+charge+'  ·  Audio '+transport) if path else 'Set HMD_PHONE locally and connect through Bluetooth')
            self.dial.set_sensitive(bool(path and not calls))
            self.controls.set_visible(bool(calls))
            self.seen.intersection_update(dict(calls))
            p,d=calls[0] if calls else (None,{})
            state=d.get('State','')
            n=d.get('LineIdentification','') or (self.last_num if state in ('dialing','alerting') else '')
            incoming=state=='incoming'
            if p!=self.call:
                self.start=None
                self.call=p
            if p and p not in self.seen:
                self.seen.add(p)
                kind='Incoming' if incoming else ('Outgoing' if state in ('dialing','alerting') else 'Call')
                with db:
                    db.execute('INSERT INTO calls VALUES (?,?,?)',(n,kind,time.strftime('%d %b %Y   %H:%M')))
                    db.execute('DELETE FROM calls WHERE rowid NOT IN (SELECT rowid FROM calls ORDER BY rowid DESC LIMIT 50)')
                self.refresh()
            who=self.names.get(n,n) or 'Private number'
            if incoming and self.alert!=p:
                self.alert=p
                note=Gio.Notification.new('Incoming call')
                note.set_body(who)
                note.set_priority(Gio.NotificationPriority.URGENT)
                app.send_notification('ring',note)
                self.win.present()
            if not incoming and self.alert:
                self.alert=None
                app.withdraw_notification('ring')
            if state=='active' and self.start is None:self.start=time.monotonic()
            elapsed=int(time.monotonic()-self.start) if self.start else 0
            timer=f'   {elapsed//60:02d}:{elapsed%60:02d}' if self.start else ''
            self.title.set_text(who if p else ('Ready to call' if path else 'Phone offline'))
            self.detail.set_text(state.capitalize()+timer if p else 'Bluetooth calling')
            self.answer.set_visible(incoming)
            self.end.set_label('Reject' if incoming else 'End')
            self.mute.set_visible(state=='active')
            self.audio.set_visible(state=='active' and transport=='idle')
    def activate(a):
        if not hasattr(a,'dialer'):a.dialer=Dialer()
        a.dialer.win.present()
    app.connect('activate',activate)
    app.run(sys.argv)
