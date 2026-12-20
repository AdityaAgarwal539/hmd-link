#!/usr/bin/env python3
"""Arch Linux: sudo pacman -S --needed python-gobject gtk4 libadwaita pavucontrol python-pyusb libusb sudo ksshaskpass noto-fonts
Run with python main.py. Uses the paired HMD only. USB tasks use sudo -A with ksshaskpass.
Close hides the window. Quit stops monitoring. Local data in ~/.local/share/hmd-dialer.
"""
__version__ = "0.0.4"

import os, time, sqlite3, re, subprocess, threading, sys
from pathlib import Path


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

import csv, datetime, json
try:
    import usb.core, usb.util
except ImportError:
    usb = None

def datekey(stamp):
    m=re.fullmatch(r'(\d\d/\d\d/\d\d,\d\d:\d\d:\d\d)([+-]\d\d)?',stamp)
    if not m: return float('-inf')
    try:
        zone=datetime.timezone(datetime.timedelta(minutes=15*int(m[2] or 0)))
        return datetime.datetime.strptime(m[1],'%y/%m/%d,%H:%M:%S').replace(tzinfo=zone).timestamp()
    except ValueError: return float('-inf')

def code_for(text):
    m=re.search(r'(?i)\b(?:otp|verification code|one.time (?:code|password)|login code|your code)\b',text)
    nums=re.findall(r'(?<!\w)\d{4,8}(?!\w)',text)
    return nums[0] if m and len(nums)==1 else ''

def network(dev):
    result=[]
    for cmd,name in [('AT+COPS?','Operator'),('AT+CEREG?','LTE registration'),('AT+CESQ','LTE signal'),('AT+CIREG?','IMS registration'),('AT+CGATT?','Packet service')]:
        try:
            raw=send(dev,cmd)
            parts=next(csv.reader([raw],skipinitialspace=True))
            if name=='Operator': value=parts[2]
            elif cmd=='AT+CEREG?': value={'1':'Home','5':'Roaming','2':'Searching','3':'Denied','0':'Offline'}.get(parts[1],'Unknown')
            elif cmd=='AT+CESQ':
                q,p=map(int,parts[4:6])
                value=(f'RSRP ≈ {p-141} dBm' if 1<=p<=96 else 'RSRP unavailable')+'  ·  '+(f'RSRQ ≈ {q/2-20:g} dB' if 1<=q<=33 else 'RSRQ unavailable')
            elif cmd=='AT+CIREG?': value='Registered' if parts[1]=='1' else 'Unregistered'
            else: value='Attached' if parts[0]=='1' else 'Detached'
        except (Rejected,ValueError,IndexError): value='Unavailable'
        result.append((name,value))
    return result

def airtel(dev):
    if send(dev,'AT+CUSD?')!='1': raise RuntimeError('USSD reporting is off.')
    old=send(dev,'AT+CSCS?')
    if old not in ('"HEX"','"IRA"','"GSM"','"UCS2"'): raise RuntimeError('Unknown character set.')
    try:
        if old!='"IRA"': send(dev,'AT+CSCS="IRA"')
        send(dev,'AT+CUSD=1,"*282#",15')
        return 'Request accepted. Check the HMD screen and press Back when done.'
    finally:
        if old!='"IRA"':
            send(dev,'AT+CSCS='+old)
            if send(dev,'AT+CSCS?')!=old: raise RuntimeError('Check phone character set.')

VID = 0x1782
PID = 0x000c
INTERFACE = 2
EP_IN = 0x81
EP_OUT = 0x02
import re




class Rejected(RuntimeError):
    pass


def send(dev, cmd):
    time.sleep(0.5)
    packet = (cmd + "\r").encode("ascii")
    if dev.write(EP_OUT, packet, timeout=3000) != len(packet):
        raise RuntimeError("Incomplete write")
    prefix = cmd[2:].rstrip("=?") + ":"
    reply = ""
    pending = bytearray()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            chunk = bytes(dev.read(EP_IN, 4096, timeout=500))
        except usb.core.USBTimeoutError:
            continue
        if not chunk:
            time.sleep(0.05)
            continue
        pending.extend(chunk)
        while b"\n" in pending:
            raw, _, pending = pending.partition(b"\n")
            line = raw.decode("ascii", "replace").strip()
            if line == "OK":
                return reply
            if line == "ERROR" or line.startswith(("+CMS ERROR:", "+CME ERROR:")):
                raise Rejected(f"{cmd} returned a modem error")
            # Ignore echoes and unrelated indications. Never dump raw SMS data.
            if cmd != "AT" and line.startswith(prefix):
                reply = line[len(prefix):].strip()
    raise RuntimeError(f"Timeout waiting for {cmd}")


def storage(dev):
    data = send(dev, "AT+CPMS?")
    match = re.match(r'^"([A-Z]{2})"\s*,\s*(\d+)\s*,\s*(\d+)(?:,|$)', data)
    if not match:
        raise RuntimeError("Cannot determine current SMS storage")
    return match.groups()


def decode_body(body, choice="Auto"):
    compact = b"".join(body.split())
    if not compact:
        return "empty", ""
    ishex = bool(re.fullmatch(rb"[a-fA-F0-9]+", compact))
    if ishex and len(compact) % 2:
        return "odd hex length", ""
    raw = bytes.fromhex(compact.decode("ascii")) if ishex else body
    if choice != "Auto":
        try:
            return choice, raw.decode(choice).lstrip("\ufeff")
        except UnicodeError:
            return "invalid " + choice, ""
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        try:
            return "UTF-16 BOM", raw.decode("utf-16")
        except UnicodeError:
            return "invalid UTF-16", ""
    try:
        utf = raw.decode("utf-8-sig")
    except UnicodeError:
        utf = None
    # UCS-2 Hindi can look like ASCII tabs followed by punctuation.
    # Prefer ordinary clean UTF-8. Only guess UTF-16 when there is evidence.
    if utf is not None and not any(ord(c)<32 and c not in "\r\n\t" for c in utf) and raw.count(9)<2:
        return ("hex UTF-8" if ishex else "plain UTF-8"), utf
    candidates=[]
    for codec in ("utf-16-be","utf-16-le"):
        try:
            text = raw.decode(codec)
        except UnicodeError:
            continue
        if not text or any(not c.isprintable() and c not in "\r\n\t\u200c\u200d" for c in text):
            continue
        indic = sum("\u0900" <= c <= "\u097f" for c in text)
        ascii_count = sum(c.isascii() for c in text)
        if (indic and (indic+ascii_count)*2 >= len(text)) or ascii_count == len(text):
            candidates.append((2*indic+ascii_count,codec,text))
    if candidates:
        _,codec,text=max(candidates,key=lambda v:v[0])
        return "estimated "+codec, text
    if utf and all(c.isprintable() or c in "\r\n\t" for c in utf):
        return "UTF-8",utf
    return "unknown encoding",""


def safe(text):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def metadata(pdu, length):
    # CMGL length excludes the SMS centre address.
    if len(pdu) != length:
        if len(pdu) != length+1+pdu[0]:
            raise ValueError
        pdu=pdu[1+pdu[0]:]
    if pdu[0]&3: raise ValueError
    idx=3+(pdu[1]+1)//2
    address=pdu[1:idx].hex()
    dcs=pdu[idx+1]
    size=pdu[idx+9]
    data=pdu[idx+10:]
    header=0
    ref=None
    if pdu[0]&64:
        header=data[0]+1
        if header>len(data): raise ValueError
        i=1
        while i<header:
            tag,n=data[i:i+2]
            i+=2
            block=data[i:i+n]
            i+=n
            if i>header: raise ValueError
            if tag in (0,8):
                if ref or n!=(3 if tag==0 else 4): raise ValueError
                total,seq=block[-2:]
                if not 1<=seq<=total: raise ValueError
                ref=(block[:-2].hex(),total,seq)
    ucs=((dcs&0xec)==8 or dcs>>4==14)
    if ucs and not header<=size<=len(data): raise ValueError
    return address,dcs,ref,data[header:size] if ucs else None


def assemble(rows,meta):
    groups={}
    output=[]
    for row in rows:
        item=meta.get(row['slot'])
        if item is None:
            row['parts']='Headers unavailable · may be partial'
            row['check']=True
            output.append(row)
            continue
        address,dcs,ref,payload=item
        if payload is not None:
            try:
                row['text']=payload.decode('utf-16-be')
                row['kind']='UCS-2'
                row['pdu_text_hex']=payload.hex()
            except UnicodeError:
                pass
        if not ref:
            output.append(row)
            continue
        ident,total,seq=ref
        key=(address,row['sender'],dcs,ident,total)
        groups.setdefault(key,[]).append((seq,row,payload))
    for key,items in groups.items():
        items.sort(key=lambda x:x[0])
        total=key[-1]
        times=[datekey(r['stamp']) for _,r,_ in items]
        unique=len(set(i for i,_,_ in items))==len(items)
        close=max(times)-min(times)<=3600
        if not unique or not close or len(items)!=total:
            for i,r,_ in items:
                r['parts']=f'Part {i}/{total} · '+('incomplete' if unique and close else 'ambiguous')
                r['check']=True
                output.append(r)
            continue
        pieces=[r for _,r,_ in items]
        merged=dict(pieces[0])
        text=None
        if all(b is not None for _,_,b in items):
            try:
                text=b''.join(b for _,_,b in items).decode('utf-16-be')
                merged['kind']='UCS-2'
            except UnicodeError: pass
        if not text and all(r['text'] for r in pieces):
            text=''.join(r['text'] for r in pieces)
            merged['kind']=' + '.join(dict.fromkeys(r['kind'] for r in pieces))
        if not text:
            for i,r,_ in items:
                r['parts']=f'Part {i}/{total} · decoding incomplete'
                r['check']=True
                output.append(r)
            continue
        merged.update(text=text,segments=pieces,parts=f'{total} parts joined',
                      slot=', '.join(str(r['slot']) for r in pieces))
        merged.pop('raw',None)
        merged.pop('pdu_text_hex',None)
        output.append(merged)
    return sorted(output,key=lambda r:datekey(r['stamp']),reverse=True)


def redisplay(record,choice):
    if choice=='Auto': return record['kind'],record['text']
    texts=[]
    for piece in record.get('segments',[record]):
        kind,text=decode_body(bytes.fromhex(piece['raw']),choice)
        if not text: return kind,''
        texts.append(text)
    return choice,''.join(texts)


def read_previous(dev,pdu=False):
    cmd = 'AT+CMGL=1' if pdu else 'AT+CMGL="REC READ"'
    time.sleep(0.5)
    packet = (cmd + "\r").encode("ascii")
    if dev.write(EP_OUT, packet, timeout=3000) != len(packet):
        raise RuntimeError("Incomplete listing request")
    buf = bytearray()
    deadline = time.monotonic() + 120
    # A message can contain an OK line. Wait for quiet before accepting it.
    terminal = re.compile(rb'(?:^|\n)(OK|ERROR|\+(?:CMS|CME) ERROR: *\d+)\r?\n[\r\n]*\Z')
    end = None
    while time.monotonic() < deadline:
        try:
            chunk = bytes(dev.read(EP_IN, 4096, timeout=500))
        except usb.core.USBTimeoutError:
            chunk = b""
        if not chunk:
            if end and time.monotonic() - last >= 0.9:
                break
            time.sleep(0.05)
            continue
        buf.extend(chunk)
        last = time.monotonic()
        end = terminal.search(buf, max(0, len(buf)-128))
        if len(buf) > 4000000:
            raise RuntimeError("Unexpectedly large listing")
    else:
        raise RuntimeError("No complete listing within 120 seconds")
    if end[1] != b"OK":
        raise Rejected("Listing failed: " + end[1].decode("ascii"))
    data = bytes(buf[:end.start()]).replace(b"\r\n", b"\n")
    headers = list(re.finditer(rb'(?m)^\+CMGL:[^\n]*', data))
    if not headers and data.strip() not in (b"", cmd.encode()):
        raise RuntimeError("Unexpected response. Private data suppressed.")
    if pdu:
        result={}
        for index,h in enumerate(headers):
            m=re.fullmatch(rb'\+CMGL:\s*(\d+),\s*1\s*,.*,\s*(\d+)\s*',h[0])
            if not m: continue
            stop=headers[index+1].start() if index+1<len(headers) else len(data)
            try:
                blob=bytes.fromhex(data[h.end():stop].decode('ascii'))
                result[int(m[1])]=metadata(blob,int(m[2]))
            except (ValueError,IndexError): continue
        return result
    rows = []
    for index, header in enumerate(headers):
        match = re.match(rb'^\+CMGL:\s*(\d{1,4})\s*,\s*"?REC READ"?\s*,', header[0])
        if not match:
            raise RuntimeError("Unexpected SMS header or status. Output suppressed.")
        stop = headers[index+1].start() if index+1 < len(headers) else len(data)
        body = data[header.end():stop].strip()
        kind, text = decode_body(body)
        fields = next(csv.reader([header[0].decode("utf-8","replace")], skipinitialspace=True))
        sender = fields[2] if len(fields)>2 else "Unknown"
        stamp = fields[4] if len(fields)>4 else ""
        rows.append(dict(slot=int(match[1]),sender=sender,stamp=stamp,kind=kind,text=text,raw=body.hex()))
    return sorted(rows,key=lambda row: datekey(row["stamp"]),reverse=True)


def probe(dev):
    send(dev, "AT")
    original = storage(dev)[0]
    mode = send(dev, "AT+CMGF?")
    if mode not in ("0", "1"):
        raise RuntimeError("Unknown SMS format. No settings changed.")
    undo = []
    failed = []
    try:
        if original != "ME":
            undo.append((f'AT+CPMS="{original}"', original))
            send(dev, 'AT+CPMS="ME"')
        name, used, capacity = storage(dev)
        if name != "ME":
            raise RuntimeError("Phone memory selection was not confirmed")
        undo.append((f"AT+CMGF={mode}", mode))
        send(dev,"AT+CMGF=1")
        rows=read_previous(dev)
        try:
            send(dev,"AT+CMGF=0")
            meta=read_previous(dev,True)
        except Rejected:
            meta={}
        messages=assemble(rows,meta)
        joined=sum('segments' in r for r in messages)
        check=sum(bool(r.get('check')) for r in messages)
        return messages,f"{used}/{capacity} slots · {joined} joined · {check} unverified or partial"
    finally:
        for cmd, expected in reversed(undo):
            try:
                send(dev, cmd)
                actual = storage(dev)[0] if cmd.startswith("AT+CPMS") else send(dev, "AT+CMGF?")
                if actual != expected:
                    raise RuntimeError("Verification mismatch")
            except Exception as exc:
                failed.append(cmd)
        if failed:
            raise RuntimeError("Check these settings manually: " + ", ".join(failed))


def access(task):
    if usb is None: raise RuntimeError("Install python-pyusb and libusb for USB features.")
    devices = list(usb.core.find(find_all=True, idVendor=VID, idProduct=PID))
    if len(devices) != 1:
        raise RuntimeError("Connect one HMD in PC Connecting mode.")

    dev = devices[0]
    claimed = False
    try:
        cfg = dev.get_active_configuration()
        intf = cfg[(INTERFACE, 0)]
        endpoints = {ep.bEndpointAddress for ep in intf if (ep.bmAttributes & 3) == 2}
        if endpoints != {EP_IN, EP_OUT} or intf.bInterfaceClass != 255:
            raise RuntimeError("Unexpected USB interface layout")

        if dev.is_kernel_driver_active(INTERFACE):
            raise RuntimeError("Interface already occupied")
        usb.util.claim_interface(dev, INTERFACE)
        claimed = True

        dev.clear_halt(EP_OUT)
        dev.clear_halt(EP_IN)

        dev.ctrl_transfer(0x21, 0x22, 0x0000, INTERFACE, b"", timeout=5000)
        time.sleep(0.050)

        dev.ctrl_transfer(0x21, 0x22, 0x0201, INTERFACE, b"", timeout=5000)
        time.sleep(0.100)

        return task(dev)
    finally:
        try:
            if claimed:
                usb.util.release_interface(dev, INTERFACE)
        finally:
            usb.util.dispose_resources(dev)


SCRIPT = Path(__file__).resolve()

def usb_job(task):
    key={probe:"inbox",network:"network",airtel:"airtel"}[task]
    if not Path('/usr/bin/sudo').exists():
        raise RuntimeError('Install sudo for USB access.')
    helper=next((p for p in ('/usr/bin/ksshaskpass','/usr/bin/ssh-askpass','/usr/bin/lxqt-openssh-askpass') if os.access(p,os.X_OK)),None)
    if not helper:
        raise RuntimeError('Install ksshaskpass for the USB password prompt.')
    env=dict(os.environ,SUDO_ASKPASS=helper)
    # sudo prompts via an external helper. Never read or save a password.
    cmd=['/usr/bin/sudo','-A','-p','HMD Dialer USB '+key+' — password for %p: ',
         '--','/usr/bin/python3','-I',str(SCRIPT),'--usb-worker',key]
    p=subprocess.run(cmd,env=env,cwd='/',stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if p.returncode:
        raise RuntimeError('USB authorization cancelled or failed. Check sudo permissions and askpass.')
    try:
        result=json.loads(p.stdout)
    except ValueError:
        raise RuntimeError('Invalid USB worker response.')
    if 'error' in result:
        raise RuntimeError(result['error'])
    return result['data']


def worker_main(key):
    if os.geteuid()!=0 or not sys.flags.isolated:
        raise SystemExit('Use the desktop app for USB tasks.')
    tasks={'inbox':probe,'network':network,'airtel':airtel}
    if key not in tasks: raise SystemExit('Unknown USB task')
    try:
        reply={'data':access(tasks[key])}
    except Exception as exc:
        reply={'error':str(exc) or 'USB request failed.'}
    print(json.dumps(reply,ensure_ascii=True))


if __name__=='__main__' and len(sys.argv)==3 and sys.argv[1]=='--usb-worker':
    worker_main(sys.argv[2])
    raise SystemExit(0)

import gi
from gi.repository import Gio, GLib

if __name__!='__main__': pass
else:
    if os.geteuid()==0: raise SystemExit('Run as your desktop user, without sudo.')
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
            self.win=Adw.ApplicationWindow(application=app,title='HMD Dialer',default_width=660,default_height=790)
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
            self.quit=button('Quit',app.quit)
            bar.pack_end(self.quit)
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
            for key,title in [('dial','Keypad'),('contacts','Contacts'),('recent','Recents'),('sms','Messages'),('net','Network')]:
                page=box()
                for side in ['top','bottom','start','end']: getattr(page,'set_margin_'+side)(16)
                scroll=Gtk.ScrolledWindow(child=page,hscrollbar_policy=Gtk.PolicyType.NEVER)
                self.stack.add_titled(scroll,key,title)
                self.pages.append(page)
            dial,contacts,recent,sms,net=self.pages
            self.tools(sms,net)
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
        def tools(self,sms,net):
            self.rows=[]
            self.busy=False
            self.usbbuttons=[]
            self.progress=label('USB · Select PC Connecting on the HMD','caption')
            self.stack.get_parent().append(self.progress)
            self.progress.set_margin_bottom(10)
            def taskbutton(title,fn):
                b=button(title,lambda:self.startusb(fn),'suggested-action')
                self.usbbuttons.append(b)
                return b
            sms.append(label('Read messages','title-2'))
            sms.append(label('Phone memory · Newest first · Verified parts are joined in SMS sequence order.','caption'))
            row=box(False)
            row.append(taskbutton('Load from USB',probe))
            self.export=button('Save plaintext JSON',self.backup)
            self.export.set_sensitive(False)
            row.append(self.export)
            row.append(button('Clear view',self.clearview))
            sms.append(row)
            self.query=Gtk.SearchEntry(hexpand=True)
            self.query.set_property('placeholder-text','Search sender or text')
            self.query.connect('search-changed',lambda *_:self.render())
            sms.append(self.query)
            self.otp=Gtk.CheckButton(label='Possible OTPs only · Codes may have expired')
            self.otp.connect('toggled',lambda *_:self.render())
            sms.append(self.otp)
            self.problem=Gtk.CheckButton(label='Show incomplete, uncertain or undecoded records')
            self.problem.connect('toggled',lambda *_:self.render())
            sms.append(self.problem)
            self.count=label('Load previously read SMS to begin.','dim-label')
            sms.append(self.count)
            self.listing=box()
            sms.append(self.listing)
            self.more=button('Show 25 more',self.extend)
            self.more.set_visible(False)
            sms.append(self.more)
            net.append(label('Mobile network','title-2'))
            net.append(taskbutton('Refresh via USB',network))
            self.stats=Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            self.stats.add_css_class('boxed-list')
            net.append(self.stats)
            net.append(Gtk.Separator())
            net.append(label('Airtel India','title-3'))
            net.append(label('Use only with an Airtel SIM and no open USSD session. The reply appears on the phone.','caption'))
            net.append(taskbutton('Request my number  ·  *282#',airtel))
            net.append(label('USB requires PC Connecting mode. Wired internet can stay off. Close other USB test scripts before connecting.','caption'))
        def startusb(self,task):
            if self.busy:return
            self.busy=True
            for b in self.usbbuttons+[self.quit]:b.set_sensitive(False)
            self.progress.set_text('USB · Approve sudo if prompted. Keep the cable connected.')
            def worker():
                try: result=usb_job(task)
                except Exception as e:
                    msg=str(e)
                    GLib.idle_add(self.finishusb,task,None,msg)
                else:GLib.idle_add(self.finishusb,task,result,None)
            threading.Thread(target=worker,daemon=False).start()
        def finishusb(self,task,result,error):
            self.busy=False
            for b in self.usbbuttons+[self.quit]:b.set_sensitive(True)
            if error is not None:
                self.progress.set_text('USB · '+(error or 'Request failed'))
                return
            msg='Updated '+time.strftime('%H:%M:%S')
            if task is probe:
                self.rows,usage=result
                msg+='  ·  '+usage+f'  ·  {sum(not r["text"] for r in self.rows)} without text'
                self.render()
            elif task is network:
                while self.stats.get_first_child(): self.stats.remove(self.stats.get_first_child())
                for name,value in result:
                    item=Adw.ActionRow(title=name,subtitle=GLib.markup_escape_text(value))
                    self.stats.append(item)
            else: msg=result
            self.progress.set_text(msg)
        def clearview(self):
            self.rows=[]
            self.query.set_text('')
            self.render()
        def backup(self):
            try:
                dest=folder/time.strftime('read-sms-%Y%m%d-%H%M%S.json')
                with os.fdopen(os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w',encoding='utf8') as f:
                    json.dump(self.rows,f,ensure_ascii=False,indent=2)
                self.progress.set_text('Unencrypted backup saved to '+str(dest))
            except OSError as e:self.progress.set_text(str(e))
        def extend(self):
            self.render(self.limit+25)
        def render(self,limit=25):
            self.limit=limit
            self.export.set_sensitive(bool(self.rows))
            while self.listing.get_first_child():self.listing.remove(self.listing.get_first_child())
            q=self.query.get_text().casefold()
            rows=[r for r in self.rows if q in (r['sender']+' '+r['text']).casefold() and
                  (not self.otp.get_active() or code_for(r['text'])) and
                  (not self.problem.get_active() or r.get('check') or r['kind'] not in ('hex UTF-8','plain UTF-8','UCS-2'))]
            self.count.set_text(f'{len(rows)} matches  ·  {len(self.rows)} loaded')
            self.more.set_visible(len(rows)>limit)
            for r in rows[:limit]:
                card=box()
                frame=Gtk.Frame(child=card)
                for side in ('top','bottom','start','end'):getattr(card,'set_margin_'+side)(12)
                head=label(r['sender'] or 'Unknown','heading')
                head.set_xalign(0)
                card.append(head)
                stamp=label(r['stamp']+'   ·   Slot '+str(r['slot'])+'   '+r.get('parts',''),'dim-label')
                stamp.set_xalign(0)
                card.append(stamp)
                body=label(r['text'].replace(chr(0),'�') or '['+r['kind']+']')
                body.set_wrap_mode(2)
                body.set_selectable(True)
                body.set_xalign(0)
                card.append(body)
                opts=['Auto','utf-16-be','utf-16-le','utf-8','latin-1']
                line=box(False)
                pick=Gtk.DropDown.new_from_strings(opts)
                detail=label(r['kind'],'caption')
                def change(widget,prop,record=r,out=body,note=detail,choices=opts):
                    kind,text=redisplay(record,choices[widget.get_selected()])
                    note.set_text(kind)
                    out.set_text(text.replace(chr(0),'�') or '[Cannot decode]')
                pick.connect('notify::selected',change)
                line.append(pick)
                line.append(detail)
                expander=Gtk.Expander(label='Try another encoding · '+r['kind'])
                expander.set_child(line)
                expander.set_expanded(not bool(r['text']))
                card.append(expander)
                code=code_for(r['text']) if not r.get('check') and 'UTF-8' in r['kind'] else ""
                if code:card.append(button('Copy possible OTP',lambda c=code:self.win.get_clipboard().set(c)))
                self.listing.append(frame)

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
            self.status.set_tooltip_text(msg)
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
            self.title.set_text(who if p else ('Ready to call' if path else 'Bluetooth offline'))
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
