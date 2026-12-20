#!/usr/bin/env python3
"""Arch Linux: sudo pacman -S --needed python-gobject gtk4 libadwaita pavucontrol python-pyusb libusb sudo ksshaskpass noto-fonts libpulse python-pyqt6 python-vobject bluez-obex wmctrl
Run with python main.py. Bluetooth phone selectable. USB targets the HMD. USB tasks use sudo -A with ksshaskpass.
Close hides the window. Quit stops monitoring. Local data in ~/.local/share/hmd-dialer.
"""
__version__ = "0.0.8"

import os, time, sqlite3, re, subprocess, threading, sys
from pathlib import Path


PHONE = ''  # Selected locally in Settings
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
    if not PHONE:return None,'offline',[]
    for path, data in objects(ROOT).items():
        if data.get(AG,{}).get('Address','').upper()==PHONE:
            calls = [(p,d[CALL]) for p,d in objects(path).items() if CALL in d and d[CALL].get('State')!='disconnected']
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


def watch_sms(dev, notify=None):
    """Bounded metadata-only test. Only the read storage is changed."""
    def emit(msg):
        if notify:notify(msg)
    pending=bytearray()
    notices=[]
    def receive():
        try:chunk=bytes(dev.read(EP_IN,4096,timeout=400))
        except usb.core.USBTimeoutError:return []
        if not chunk:
            time.sleep(.05)
            return []
        pending.extend(chunk)
        if len(pending)>65536:raise RuntimeError('Unexpected USB reply length')
        lines=[]
        while b'\n' in pending:
            raw,_,tail=pending.partition(b'\n')
            pending[:]=tail
            line=raw.decode('ascii','replace').strip()
            event=re.fullmatch(r'\+CMTI:\s*"?([A-Z]{2})"?\s*,\s*(\d{1,6})',line)
            if event:notices.append(event.groups())
            else:lines.append(line)
        return lines
    def ask(cmd):
        data=(cmd+'\r').encode('ascii')
        if dev.write(EP_OUT,data,timeout=3000)!=len(data):raise RuntimeError('Short USB write')
        end=time.monotonic()+8
        result=''
        while time.monotonic()<end:
            for line in receive():
                if line=='OK':return result
                if line.startswith(('ERROR','+CMS ERROR','+CME ERROR')):raise Rejected(cmd+' rejected')
                if line.startswith(('+CNMI:', '+CPMS:')):result=line.split(':',1)[1].strip()
        raise RuntimeError(cmd+' timed out')
    def counts():
        data=re.findall(r'"(ME|SM)"\s*,\s*(\d+)\s*,\s*(\d+)',ask('AT+CPMS?'))
        if not data:raise RuntimeError('Cannot verify storage')
        return data[0][0],{k:int(n) for k,n,_ in data}
    def config():
        raw=re.sub(r'\s+','',ask('AT+CNMI?'))
        if not re.fullmatch(r'[0-3],[0-3],[0-3],[0-2],[01]',raw):
            raise RuntimeError('Cannot verify notification settings')
        return raw
    ask('AT')
    original=counts()[0]
    old=config()
    desired='2,1,'+','.join(old.split(',')[2:])
    undo=[]
    try:
        if original!='ME':
            undo.append(('AT+CPMS="'+original+'"',lambda:counts()[0]==original))
            ask('AT+CPMS="ME"')
        selected,base=counts()
        if selected!='ME':raise RuntimeError('Phone memory unavailable')
        enabled=True
        if old!=desired:
            undo.append(('AT+CNMI='+old,lambda:config()==old))
            try:
                ask('AT+CNMI='+desired)
                enabled=config()==desired
            except Rejected:enabled=False
        notices.clear()
        hint='Listening + checking storage' if enabled else 'Notifications unavailable · checking storage'
        emit(hint+' · Send one ordinary test SMS now (90 s).')
        start=time.monotonic()
        deadline=start+90
        poll=start+5
        increased=None
        while time.monotonic()<deadline:
            receive()
            now=time.monotonic()
            if now>=poll and not notices:
                _,current=counts()
                for k,v in base.items():
                    if current.get(k,v)>v and not increased:
                        increased=(k,v,current[k])
                        deadline=min(deadline,now+8)
                        emit('Storage increased · Waiting briefly for a USB indication…')
                if not increased:emit(f'{hint} · {max(0,int(deadline-now))} s left')
                poll=now+5
            if notices:
                k,slot=notices[0]
                result=f'+CMTI received · {k} slot {slot}'
                break
        else:
            if increased:
                k,a,b=increased
                result=f'{k} usage increased from {a} to {b} · No +CMTI observed'
            else:result='No +CMTI or increase in monitored storage observed'
    finally:
        failed=[]
        for cmd,verify in reversed(undo):
            try:
                ask(cmd)
                if not verify():failed.append(cmd)
            except Exception:failed.append(cmd)
        if failed:raise RuntimeError('Restoration unverified. Check '+', '.join(failed))
    return result+' · Original settings verified'

def monitor_worker(update):
    helper=next((p for p in ('/usr/bin/ksshaskpass','/usr/bin/ssh-askpass','/usr/bin/lxqt-openssh-askpass') if os.access(p,os.X_OK)),None)
    if not helper:raise RuntimeError('Install ksshaskpass for the USB password prompt.')
    cmd=['/usr/bin/sudo','-A','-p','HMD SMS test — password for %p: ','--','/usr/bin/python3','-I',str(SCRIPT),'--usb-worker','monitor']
    answer=None
    with subprocess.Popen(cmd,env=dict(os.environ,SUDO_ASKPASS=helper),cwd='/',stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as child:
        for line in child.stdout:
            try:item=json.loads(line)
            except ValueError:continue
            if 'notice' in item:update(item['notice'])
            else:answer=item
    if child.returncode or not answer:raise RuntimeError('USB test stopped. Check sudo permission and phone connection.')
    if 'error' in answer:raise RuntimeError(answer['error'])
    return answer['data']


def worker_main(key):
    def notify(msg):
        try:print(json.dumps(dict(notice=msg)),flush=True)
        except BrokenPipeError:pass

    if os.geteuid()!=0 or not sys.flags.isolated:
        raise SystemExit('Use the desktop app for USB tasks.')
    tasks={'monitor':lambda dev:watch_sms(dev,notify),'inbox':probe,'network':network,'airtel':airtel}
    if key not in tasks: raise SystemExit('Unknown USB task')
    try:
        reply={'data':access(tasks[key])}
    except Exception as exc:
        reply={'error':str(exc) or 'USB request failed.'}
    print(json.dumps(reply,ensure_ascii=True))


if __name__=='__main__' and len(sys.argv)==3 and sys.argv[1]=='--usb-worker':
    worker_main(sys.argv[2])
    raise SystemExit(0)

import shutil, tempfile, wave, math, array

def migrate(conn):
    # Keep the original tables and column counts for v3 compatibility.
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS contacts(number TEXT PRIMARY KEY,name TEXT);
    CREATE TABLE IF NOT EXISTS calls(number TEXT,kind TEXT,stamp TEXT);
    CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY,value TEXT);
    CREATE TABLE IF NOT EXISTS portraits(number TEXT PRIMARY KEY,picture BLOB);
    CREATE TABLE IF NOT EXISTS details(id INTEGER PRIMARY KEY,seconds INTEGER,device TEXT);
    CREATE TRIGGER IF NOT EXISTS clear_call_details AFTER DELETE ON calls
        BEGIN DELETE FROM details WHERE id=OLD.rowid; END;
    CREATE TRIGGER IF NOT EXISTS clear_new_details AFTER INSERT ON calls
        BEGIN DELETE FROM details WHERE id=NEW.rowid; END;
    """)

def duration(sec):
    return '' if sec is None else f'  ·  {sec//60:02}:{sec%60:02}'

class Journal:
    def __init__(self,conn):
        self.conn=conn
        self.live={}
    def update(self,calls,fallback='',lost=False):
        changed=False
        now=time.monotonic()
        with self.conn as c:
            for path in set(self.live)-set(dict(calls)):
                rid,start,kind=self.live.pop(path)
                if kind=='Outgoing' and start is None:
                    c.execute('UPDATE calls SET kind=? WHERE rowid=?',('Interrupted' if lost else 'Outgoing · unanswered',rid))
                if kind=='Incoming' and start is None:
                    c.execute('UPDATE calls SET kind=? WHERE rowid=?',('Interrupted' if lost else 'Missed',rid))
                if start is not None:
                    c.execute('UPDATE details SET seconds=? WHERE id=?',(int(now-start),rid))
                changed=True
            for path,d in calls:
                state=d.get('State','')
                outgoing=state in ('dialing','alerting')
                n=d.get('LineIdentification') or (fallback if outgoing else '')
                if path not in self.live:
                    kind='Incoming' if state in ('incoming','waiting') else 'Outgoing' if outgoing else 'Call'
                    rid=c.execute('INSERT INTO calls VALUES(?,?,?)',(n,kind,time.strftime('%d %b %Y   %H:%M'))).lastrowid
                    c.execute('INSERT INTO details VALUES(?,?,?)',(rid,None,PHONE))
                    self.live[path]=[rid,None,kind]
                    changed=True
                entry=self.live[path]
                if state=='active' and entry[1] is None:
                    entry[1]=now
                if n and c.execute('UPDATE calls SET number=? WHERE rowid=? AND number<>?',(n,entry[0],n)).rowcount:
                    changed=True
        return changed
    def reject(self,path):
        if path in self.live and self.live[path][1] is None:
            row=self.live[path]
            row[2]='Declined'
            with self.conn:self.conn.execute("UPDATE calls SET kind='Declined' WHERE rowid=?",(row[0],))

def paired():
    result={}
    for path,props in invoke('/',OM,'GetManagedObjects',system=True)[0].items():
        d=props.get('org.bluez.Device1',{})
        if d.get('Paired') and d.get('Address'):
            result[d['Address'].upper()]=(path,d.get('Alias','Phone'),d.get('Connected',False))
    return result

def connect_phone():
    entry=paired().get(PHONE)
    if not entry:raise ValueError('Pair the phone in Bluetooth settings first.')
    if not entry[2]:invoke(entry[0],'org.bluez.Device1','Connect',system=True)
    return 'Bluetooth connection requested'

def import_book(addr):
    import vobject
    bus=Gio.bus_get_sync(Gio.BusType.SESSION,None)
    def call(path,interface,method,args=None):
        return bus.call_sync('org.bluez.obex',path,interface,method,args,None,Gio.DBusCallFlags.NONE,30000,None).unpack()
    root='/org/bluez/obex'
    client='org.bluez.obex.Client1'
    pb='org.bluez.obex.PhonebookAccess1'
    session=call(root,client,'CreateSession',GLib.Variant('(sa{sv})',(addr,{'Target':GLib.Variant('s','pbap')})))[0]
    try:
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/'phone.vcf'
            call(session,pb,'Select',GLib.Variant('(ss)',('int','pb')))
            transfer,props=call(session,pb,'PullAll',GLib.Variant('(sa{sv})',(str(target),{})))
            deadline=time.monotonic()+90
            while props.get('Status')!='complete':
                if props.get('Status')=='error' or time.monotonic()>deadline:
                    raise RuntimeError('Contact transfer failed or timed out.')
                time.sleep(.35)
                props=call(transfer,'org.freedesktop.DBus.Properties','GetAll',GLib.Variant('(s)',('org.bluez.obex.Transfer1',)))[0]
            people={}
            for card in vobject.readComponents(target.read_text(errors='replace')):
                name=str(getattr(getattr(card,'fn',None),'value','') or getattr(getattr(card,'n',None),'value','')).strip()
                photo=getattr(getattr(card,'photo',None),'value',None)
                if not isinstance(photo,bytes) or len(photo)>3000000:photo=None
                for tel in card.contents.get('tel',[]):
                    try:n=clean(str(tel.value).removeprefix('tel:'))
                    except ValueError: continue
                    if name:people[n]=(name,photo)
            return people
    finally:
        try:call(root,client,'RemoveSession',GLib.Variant('(o)',(session,)))
        except GLib.Error:pass

def pact(*args):
    return subprocess.check_output(['pactl',*map(str,args)],timeout=4,stderr=subprocess.STDOUT)
def items(name):
    return json.loads(pact('-f','json','list',name))
def streams():
    return items('sink-inputs'),items('source-outputs')
def audio_devices():
    return [[('','Follow system default')]+[(x['name'],x.get('description') or x['name']) for x in items(t)
             if not x['name'].endswith('.monitor') and (not PHONE or PHONE.replace(':','_') not in x['name'])] for t in ('sinks','sources')]
def call_streams(stream_pair,addr):
    result=[]
    for side,ls in zip(('input','output'),stream_pair):
        name='bluez_'+side+'.'+addr.replace(':','_')
        hits=[x for x in ls if x.get('properties',{}).get('node.name','').split('.')[:2]==name.split('.')]
        result.append(hits[0] if len(hits)==1 else None)
    return result
def meeting(pair):
    for x in pair[1]:
        if x.get('corked') or x.get('mute'):continue
        props=x.get('properties',{})
        if 'bluez_' in props.get('node.name','') or props.get('application.name')=='HMD capture':continue
        title=' '.join(str(props.get(k,'')) for k in ('application.name','application.process.binary','media.name','application.id'))
        if re.search(r'zoom|teams|discord|slack|google meet|meet.google|webex',title,re.I):return True
    return False

def route(pair,prefs):
    rx,tx=call_streams(pair,PHONE)
    if rx:
        if prefs.get('speaker'):
            dest=prefs['speaker']
            if dest=='@DEFAULT_SINK@':dest=pact('get-default-sink').decode().strip()
            if PHONE.replace(':','_') not in dest:pact('move-sink-input',rx['index'],dest)
        if 'volume' in prefs:pact('set-sink-input-volume',rx['index'],str(prefs['volume'])+'%')
    if tx and prefs.get('mic'):
        dest=prefs['mic']
        if dest=='@DEFAULT_SOURCE@':dest=pact('get-default-source').decode().strip()
        if PHONE.replace(':','_') not in dest and not dest.endswith('.monitor'):pact('move-source-output',tx['index'],dest)
    return bool(rx),bool(tx)

def tone_file(kind):
    path=folder/(kind+'.wav')
    freqs=(660,880) if kind=='ring' else (425,450)
    rate=16000
    samples=array.array('h')
    for i in range(rate*4):
        t=i/rate
        on=t<1.1 if kind!='ring' else t<.36 or .50<t<.86
        samples.append(int(2200*sum(math.sin(math.tau*f*t) for f in freqs)) if on else 0)
    if sys.byteorder!='little':samples.byteswap()
    with wave.open(str(path),'wb') as w:
        w.setparams((1,2,rate,0,'NONE',''));w.writeframes(samples.tobytes())
    return path

class Recording:
    # Monitor only the identified call playback. Never record the default system mix.
    def __init__(self):
        self.stop=threading.Event()
        self.processes=[]
        self.bound=None
    def capture(self):
        import selectors
        rx,tx=call_streams(streams(),PHONE)
        if not rx or not tx or tx.get('mute') or tx.get('source') is None:
            raise RuntimeError('Recording requires two identified, unmuted phone streams.')
        self.bound=(rx['index'],tx['index'],tx['source'])
        if self.stop.is_set():return 'Recording cancelled'
        target=folder/time.strftime('call-%Y%m%d-%H%M%S.wav')
        args=['parec','--raw','--format=s16le','--rate=16000','--channels=1','--latency-msec=60','--client-name=HMD capture']
        chunks=[bytearray(),bytearray()]
        with selectors.DefaultSelector() as sel:
            try:
                for i,opt in enumerate(['--monitor-stream='+str(rx['index']),'--device='+str(tx['source'])]):
                    p=subprocess.Popen(args+[opt],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                    self.processes.append(p)
                    sel.register(p.stdout,selectors.EVENT_READ,i)
                with os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f,wave.open(f,'wb') as w:
                    w.setparams((2,2,16000,0,'NONE',''))
                    last=time.monotonic()
                    while not self.stop.is_set():
                        for key,_ in sel.select(.2):
                            data=os.read(key.fd,8192)
                            if not data:raise RuntimeError('Audio capture ended. Check parec support.')
                            chunks[key.data].extend(data)
                        size=min(map(len,chunks))//2*2
                        if size:
                            stereo=bytearray(size*2)
                            for i,buf in enumerate(chunks):
                                stereo[2*i::4]=buf[:size:2]
                                stereo[2*i+1::4]=buf[1:size:2]
                                del buf[:size]
                            w.writeframesraw(stereo)
                            last=time.monotonic()
                        if time.monotonic()-last>4:raise RuntimeError('Missing call audio. Recording stopped.')
                return 'Saved '+str(target)
            finally:
                for p in self.processes:
                    if p.poll() is None:p.terminate()
                    try:p.wait(1)
                    except subprocess.TimeoutExpired:p.kill();p.wait()
                    p.stdout.close()

def tray_main():
    from PyQt6 import QtWidgets as Q,QtGui as G,QtCore as C
    a=Q.QApplication([sys.argv[0]])
    a.setQuitOnLastWindowClosed(False)
    if not Q.QSystemTrayIcon.isSystemTrayAvailable():return
    tray=Q.QSystemTrayIcon()
    menu=Q.QMenu()
    def emit(value): print(value,flush=True)
    for key,title in [('open','Show dialer'),('connect','Connect phone'),('mini','Call window'),('answer','Answer'),('mute','Toggle mute'),('end','End / decline'),('quit','Quit')]:
        menu.addAction(title).triggered.connect(lambda checked=False,k=key:emit(k))
    tray.setContextMenu(menu)
    tray.activated.connect(lambda reason:emit('open') if reason==Q.QSystemTrayIcon.ActivationReason.Trigger else None)
    def change(status):
        pix=G.QPixmap(48,48);pix.fill(C.Qt.GlobalColor.transparent)
        painter=G.QPainter(pix);painter.setRenderHint(G.QPainter.RenderHint.Antialiasing)
        painter.setPen(C.Qt.PenStyle.NoPen);painter.setBrush(G.QColor({'offline':'#778392','ready':'#0b9869','call':'#d73850'}[status]))
        painter.drawEllipse(2,2,44,44);painter.setPen(G.QColor('white'))
        painter.setFont(G.QFont('Sans',19));painter.drawText(pix.rect(),C.Qt.AlignmentFlag.AlignCenter,'☎');painter.end()
        tray.setIcon(G.QIcon(pix));tray.setToolTip('HMD Dialer · '+status)
    change('offline');tray.show()
    class Bridge(C.QObject):
        state=C.pyqtSignal(str)
    bridge=Bridge()
    bridge.state.connect(lambda x:a.quit() if x=='exit' else change(x))
    def listen():
        for l in sys.stdin:bridge.state.emit(l.strip())
        bridge.state.emit('exit')
    threading.Thread(target=listen,daemon=True).start()
    a.exec()

if __name__=='__main__' and sys.argv[1:]==['--tray']:
    if os.geteuid():tray_main()
    raise SystemExit()

import gi
from gi.repository import Gio, GLib

if __name__!='__main__': pass
else:
    if os.geteuid()==0: raise SystemExit('Run as your desktop user, without sudo.')
    gi.require_version('Gtk','4.0')
    gi.require_version('Adw','1')
    from gi.repository import Gtk,Adw,Gdk
    def pad(w,n):
        for side in ("start","end","top","bottom"):getattr(w,"set_margin_"+side)(n)
    DEMO='--demo' in sys.argv
    if DEMO:sys.argv.remove('--demo')
    GLib.set_application_name('HMD Companion')
    folder=Path.home()/'.local/share/hmd-dialer'
    if DEMO:
        sandbox=tempfile.TemporaryDirectory()
        folder=Path(sandbox.name)
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    os.umask(0o077)
    old_database=(folder/'calls.db').is_file()
    db=sqlite3.connect(folder/'calls.db')
    before=folder/'before-v4.sqlite'
    if old_database and not before.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            snapshot_file=Path(tmp)/'backup.db'
            target=sqlite3.connect(snapshot_file)
            try:db.backup(target)
            finally:target.close()
            snapshot_file.replace(before)
    migrate(db)
    saved=db.execute("SELECT value FROM preferences WHERE key='phone'").fetchone()
    if saved and re.fullmatch(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}',saved[0]):PHONE=saved[0]
    app=Adw.Application(application_id='local.hmd.CompanionDemo' if DEMO else 'local.hmd.Dialer')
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
            self.win=Adw.ApplicationWindow(application=app,title='HMD Companion',default_width=1080,default_height=790)
            self.win.set_hide_on_close(True)
            self.win.set_icon_name('call-start-symbolic')
            self.win.add_css_class('hmd')
            self.gateway=self.call=self.start=self.alert=None
            self.names={}
            self.reading=self.working=False
            self.charge=None
            self.next_check=0
            self.last_num=''
            self.revision=0
            self.current_calls=[]
            self.transport='offline'
            self.ending=None
            self.demo_seeded=False
            self.thread=None
            main=box()
            self.win.set_content(main)
            css=Gtk.CssProvider()
            css.load_from_data(b'.hmd .hero {background:linear-gradient(115deg,#113a41,#116d63);color:white;border-radius:22px;padding:24px;} .hmd .bubble {border-radius:16px;padding:15px;background:alpha(#29a98a,.12);} .hmd .navigation {background:alpha(#578d8a,.08);padding:12px;} .hmd .workspace {padding:6px 14px;} .hmd .keypad .keypad button {border-radius: 18px; font-weight: 600;} .hmd .keypad .suggested-action {background: #087a58; color: white;} .hmd .keypad entry {border-radius: 16px; padding: 10px;} .hmd .keypad {margin: 10px 40px;}')
            Gtk.StyleContext.add_provider_for_display(self.win.get_display(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            bar=Adw.HeaderBar()
            main.append(bar)
            bar.pack_start(button('Sound',self.sound))
            bar.pack_start(button('Call window',lambda:self.popup.present() if self.call else self.report('No active call')))
            bar.pack_end(button('Connect',self.connect_device))
            self.quit=button('Quit',app.quit)
            bar.pack_end(self.quit)
            self.status=label('Connecting…','dim-label')
            bodyrow=box(False)
            bodyrow.set_vexpand(True)
            main.append(bodyrow)
            rail=box()
            rail.set_size_request(195,-1)
            rail.add_css_class('navigation')
            bodyrow.append(rail)
            toggle=Gtk.ToggleButton(icon_name='sidebar-show-symbolic',active=True)
            toggle.connect('toggled',lambda w:rail.set_visible(w.get_active()))
            bar.pack_start(toggle)
            rail.append(label('HMD Companion','title-3'))
            rail.append(label('DEMO MODE' if DEMO else 'Device workspace','caption'))
            main=box()
            main.set_hexpand(True)
            bodyrow.append(main)
            bar.set_title_widget(self.status)
            self.title=label('HMD Touch 4G','title-2')
            self.detail=label()
            self.active_info=label('','heading')
            main.append(self.active_info)
            self.repair_button=button('Already ended on phone? Reconnect Bluetooth',self.repair,'flat')
            self.repair_button.set_visible(False)
            main.append(self.repair_button)
            self.active_info.set_visible(False)
            self.controls=box(False)
            self.controls.set_homogeneous(True)
            self.controls.set_margin_start(14)
            self.controls.set_margin_end(14)
            main.append(self.controls)
            self.answer=button('Answer',lambda:self.run('Answer'),'suggested-action')
            self.end=button('End',lambda:self.run('Hangup'),'destructive-action')
            self.mute=button('Mute / live',lambda:self.run('Mute'))
            self.audio=button('Transfer',lambda:self.run('Activate'))
            self.rec=button('Record',self.record)
            for b in (self.answer,self.end,self.mute,self.audio,self.rec): self.controls.append(b)
            self.controls.set_visible(False)
            self.message=label('Demo · No phone connection. Quit to discard sample data.' if DEMO else 'Close to keep listening for calls. Quit to stop.','caption')
            main.append(self.message)
            self.stack=Gtk.Stack(vexpand=True,transition_type=Gtk.StackTransitionType.CROSSFADE)
            main.append(self.stack)
            sidebar=Gtk.StackSidebar(stack=self.stack,vexpand=True)
            rail.append(sidebar)
            self.stack.connect('notify::visible-child-name',lambda w,*_:self.listfiles() if w.get_visible_child_name()=='backups' and hasattr(self,'files') else None)
            self.pages=[]
            pages=[('home','Home','go-home-symbolic'),('dial','Keypad','call-start-symbolic'),('recent','Calls','document-open-recent-symbolic'),('contacts','Contacts','avatar-default-symbolic'),('sms','Messages','mail-unread-symbolic'),('codes','OTP centre','dialog-password-symbolic'),('net','Network','network-cellular-signal-good-symbolic'),('backups','Backups','drive-harddisk-symbolic'),('settings','Settings','preferences-system-symbolic')]
            for key,title,icon in pages:
                page=box()
                page.add_css_class('workspace')
                pad(page,12)
                page.append(self.heading(title,'title-1'))
                scroll=Gtk.ScrolledWindow(child=page,hscrollbar_policy=Gtk.PolicyType.NEVER)
                item=self.stack.add_titled(scroll,key,title)
                item.set_icon_name(icon)
                self.pages.append(page)
            home,dial,recent,contacts,sms,codes,net,backups,panel=self.pages
            dial.add_css_class('keypad')
            self.dashboard(home,codes,backups)
            if DEMO:rail.append(button('Simulate call',lambda:self.show('/demo','idle',[('/sample',dict(State='incoming',LineIdentification='10001'))]) if not self.call else None))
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
            self.number.connect('activate',lambda *_:self.run('Dial') if self.dial.get_sensitive() else None)
            self.dial.set_sensitive(False)
            dial.append(self.dial)
            self.name=Gtk.Entry(placeholder_text='Contact name')
            self.contactnum=Gtk.Entry(placeholder_text='Phone number')
            contacts.append(self.name)
            contacts.append(self.contactnum)
            contacts.append(button('Save contact',self.save))
            self.bookbtn=button('Import phone contacts and photos via Bluetooth',self.book)
            contacts.append(self.bookbtn)
            contacts.append(label('PBAP required. Adds missing contacts locally and preserves existing names.','caption'))
            self.find=Gtk.SearchEntry()
            self.find.set_property('placeholder-text','Search contacts or numbers')
            self.find.connect('search-changed',self.people_view)
            contacts.append(self.find)
            self.people=box()
            contacts.append(self.people)
            recent.append(button('Clear local history',self.clear_calls))
            self.history=box()
            recent.append(self.history)
            self.setup(panel)
            if DEMO:
                self.charge=78
                self.rows,self.usage=self.demo_data()
                self.refresh()
                self.render()
                self.refresh_messages()
                self.startusb(network)
                self.show('/demo','idle',[])
                GLib.timeout_add(1000,self.demo_tick)
                return
            self.refresh()
            if not PHONE:self.navigate('settings')
            self.subscribe_calls()
            GLib.timeout_add(750,self.poll)
            self.poll()
        def navigate(self,key):
            self.stack.set_visible_child_name(key)
            if key=="backups":self.listfiles()
        def heading(self,text,style='title-3'):
            w=label(text,style)
            w.set_xalign(0)
            return w
        def dashboard(self,home,codes,backups):
            self.usage='No SMS snapshot'
            self.signal='No network snapshot'
            self.last_sms=''
            hero=box()
            hero.add_css_class('hero')
            hero.append(self.heading('DEMO   /   SAMPLE DATA' if DEMO else 'MY DEVICE','caption'))
            hero.append(self.heading('HMD Touch 4G','title-1'))
            self.summary= self.heading('')
            hero.append(self.summary)
            self.title.set_xalign(0)
            self.detail.set_xalign(0)
            hero.append(self.title)
            hero.append(self.detail)
            home.append(hero)
            quick=box(False)
            quick.set_homogeneous(True)
            for title,fn in [('Open keypad',lambda:self.navigate('dial')),('Load SMS',lambda:self.startusb(probe)),('Check signal',lambda:self.startusb(network))]:
                b=button(title,fn)
                b.add_css_class('pill')
                quick.append(b)
            home.append(quick)
            tiles=box(False)
            tiles.set_homogeneous(True)
            self.tiles=[]
            for caption,key in [('Calls','recent'),('Contacts','contacts'),('Read SMS','sms')]:
                b=button('',lambda key=key:self.navigate(key))
                inside=box()
                pad(inside,10)
                inside.append(self.heading(caption,'dim-label'))
                metric=self.heading('—','title-1')
                inside.append(metric)
                self.tiles.append(metric)
                b.set_child(inside)
                b.add_css_class('card')
                tiles.append(b)
            home.append(tiles)
            self.storage_info=self.heading('','dim-label')
            home.append(self.storage_info)
            self.storage_bar=Gtk.ProgressBar()
            home.append(self.storage_bar)
            home.append(self.heading('Recent activity'))
            self.timeline=box()
            home.append(self.timeline)
            codes.append(self.heading('From previously read SMS. Check the timestamp before use. Copying shares a code with the system clipboard.','dim-label'))
            self.codecards=box()
            codes.append(self.codecards)
            backups.append(self.heading('Local snapshots'))
            backups.append(self.heading('Save loaded SMS as plaintext JSON. Private messages and codes are included. The database backup covers local contacts, settings and calls.','dim-label'))
            backups.append(button('Save loaded messages',lambda:self.backup() if self.rows else self.report('Load messages first.')))
            backups.append(button('Back up contacts and calls',self.dbcopy))
            backups.append(button('Open data folder',lambda:subprocess.Popen(['xdg-open',str(folder)])))
            self.files=box()
            backups.append(self.files)
            self.listfiles()
        def listfiles(self):
            self.empty(self.files)
            for path in sorted([*folder.glob('*.sqlite'),*folder.glob('*.json'),*folder.glob('*.wav')],key=lambda f:f.stat().st_mtime,reverse=True)[:25]:
                if path.name in ('ring.wav','back.wav'):continue
                self.files.append(self.heading(path.name+'   ·   '+str(path.stat().st_size//1024)+' KB','caption'))
        def dbcopy(self):
            path=folder/time.strftime('contacts-calls-%Y%m%d-%H%M%S.sqlite')
            if path.exists():return
            try:
                dst=sqlite3.connect(path)
                try:db.backup(dst)
                finally:dst.close()
                self.listfiles()
                self.report('Backup saved in '+str(folder))
            except (OSError,sqlite3.Error) as e:self.report(e)
        def empty(self,w):
            while w.get_first_child():w.remove(w.get_first_child())
        def overview(self):
            if not hasattr(self,'timeline'):return
            self.summary.set_text(self.signal)
            counts=[db.execute('SELECT count(*) FROM calls').fetchone()[0],len(self.names),len(self.rows)]
            for w,c in zip(self.tiles,counts):w.set_text(str(c))
            self.storage_info.set_text(self.usage+'  '+self.last_sms)
            match=re.search(r'(\d+)/(\d+)',self.usage)
            self.storage_bar.set_visible(bool(match))
            if match:self.storage_bar.set_fraction(min(1,int(match[1])/max(1,int(match[2]))))
            self.empty(self.timeline)
            events=[]
            for n,k,t,sec in list(self.logs())[:8]:
                try:stamp=datetime.datetime.strptime(t,'%d %b %Y   %H:%M').timestamp()
                except ValueError:stamp=0
                events.append((stamp,self.names.get(n,n) or 'Private',k+duration(sec),t,lambda n=n:self.profile(n)))
            for r in self.rows[:8]:
                n=r['sender']
                events.append((datekey(r['stamp']),self.names.get(n,n),'SMS',r['stamp'],lambda n=n:self.open_thread(n)))
            if not events:self.timeline.append(self.heading('Call history and loaded messages will appear here.','dim-label'))
            for _,name,kind,t,fn in sorted(events,key=lambda e:e[0],reverse=True)[:6]:
                b=button('',fn,'flat')
                line=box(False)
                lhs=self.heading(name[:24]+'   ·   '+kind,'heading')
                lhs.set_hexpand(True)
                line.append(lhs)
                line.append(label(t,'caption'))
                b.set_child(line)
                self.timeline.append(b)
        def refresh_messages(self):
            self.empty(self.codecards)
            matches=[(r,code_for(r['text'])) for r in self.rows if not r.get('check') and code_for(r['text'])]
            if not matches:self.codecards.append(self.heading('No matching codes in loaded messages.','dim-label'))
            for r,c in matches[:30]:
                line=box(False)
                line.add_css_class('bubble')
                desc=self.heading(r['sender']+'   ·   '+r['stamp'])
                desc.set_hexpand(True)
                line.append(desc)
                code=label('•'*len(c),'title-3')
                line.append(code)
                def reveal(code=code,c=c):
                    code.set_text(c if code.get_text()!=c else '•'*len(c))
                line.append(button('Reveal / hide',reveal))
                line.append(button('Copy',lambda c=c:self.win.get_clipboard().set(c)))
                self.codecards.append(line)
            self.overview()
        def open_thread(self,sender):
            self.query.set_text('')
            self.otp.set_active(False)
            self.problem.set_active(False)
            self.thread=sender
            self.navigate('sms')
            self.render()
        def back_threads(self):
            self.thread=None
            self.render()
        def conversation_list(self,rows):
            groups={}
            for r in rows:groups.setdefault(r['sender'],[]).append(r)
            self.more.set_visible(len(groups)>self.limit)
            self.count.set_text(f'{len(groups)} conversations  ·  {len(rows)} matching messages')
            if not groups:self.listing.append(self.heading('Load previously read messages or adjust the filters.','dim-label'))
            for sender,group in list(groups.items())[:self.limit]:
                first=group[0]
                card=button('',lambda sender=sender:self.open_thread(sender),'flat')
                line=box(False)
                face=Adw.Avatar(size=42,show_initials=True)
                self.avatar(face,sender)
                line.append(face)
                info=box()
                info.set_hexpand(True)
                info.append(self.heading(self.names.get(sender,sender) or 'Unknown','heading'))
                preview='Possible verification code' if code_for(first['text']) else ' '.join(first['text'].split())[:64]
                info.append(self.heading(preview or 'Unknown encoding','dim-label'))
                line.append(info)
                line.append(label(first['stamp'][:8]+'   ·   '+str(len(group)),'caption'))
                card.set_child(line)
                self.listing.append(card)
        def demo_data(self):
            if not self.demo_seeded:
                self.demo_seeded=True
                with db:
                    db.executemany('INSERT INTO contacts VALUES (?,?)',[('10001','Demo One'),('10002','Demo Two'),('10003','Demo Three')])
                    for i,(n,k) in enumerate([('10001','Incoming'),('10003','Missed'),('10002','Outgoing')]):
                        db.execute('INSERT INTO calls VALUES(?,?,?)',(n,k,time.strftime('%d %b %Y   %H:%M',time.localtime(time.time()-3600*(i+1)))))
            rows=[]
            for i,(n,t) in enumerate([('10001','See you by the library at six.'),('DEMO','Your verification code is 000000.'),('10002','नमस्ते! कल मिलते हैं।'),('10001','Could you bring the book?'),('RAIL','Your train leaves at 07:45 tomorrow.')]):
                stamp=time.strftime('%y/%m/%d,%H:%M:%S+00',time.gmtime(time.time()-1800-i*2400))
                rows.append(dict(sender=n,text=t,slot=i+1,stamp=stamp,kind='hex UTF-8',raw=t.encode().hex().encode().hex()))
            return rows,'5/300 slots used · Sample data'
        def demo_tick(self):
            if self.call and self.state=='active':
                self.show('/demo','active',[('/sample',dict(State='active',LineIdentification=self.last_num))])
            return True
        def demo_action(self,method):
            if method=='Dial':
                try:self.last_num=clean(self.number.get_text())
                except ValueError as e:return self.report(e)
                self.show('/demo','active',[('/sample',dict(State='active',LineIdentification=self.last_num))])
            elif method=='Hangup':self.show('/demo','idle',[])
            elif method=='Answer':
                self.last_num='10001'
                self.show('/demo','active',[('/sample',dict(State='active',LineIdentification='10001'))])
            else:self.report('Demo mode · Hardware controls disabled')
        def setup(self,panel):
            self.prefs=dict(db.execute('SELECT key,value FROM preferences'))
            self.journal=Journal(db)
            self.state=''
            self.tone=self.player=self.recorder=self.tray=self.silenced=None
            self.audiobusy=self.voip=self.quiet=self.syncing=False
            self.toolsopen=False
            self.traystate=''
            self.epoch=0
            self.pulse=0
            self.applied=None
            self.oldcall=None
            self.last_fail=0
            self.make_popup()
            panel.append(label('Bluetooth phone','title-3'))
            self.phones=Gtk.ComboBoxText()
            panel.append(self.phones)
            row=box(False)
            row.set_homogeneous(True)
            row.append(button('Find paired devices',self.devices))
            row.append(button('Use selected',self.choose))
            row.append(button('Connect',self.connect_device))
            panel.append(row)
            panel.append(label('Only Bluetooth follows this selection. USB tools always target your HMD. Contacts and recents stay local and shared.','caption'))
            panel.append(Gtk.Separator())
            panel.append(label('Call audio','title-3'))
            self.outputs=Gtk.ComboBoxText()
            self.inputs=Gtk.ComboBoxText()
            for name,widget,key in [('Speaker',self.outputs,'speaker'),('Microphone',self.inputs,'mic')]:
                panel.append(label(name,'caption'))
                panel.append(widget)
                widget.connect('changed',self.output_change,key)
            panel.append(button('Refresh audio devices',self.sounds))
            self.level=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,100,1)
            self.level.set_value(int(self.prefs.get('volume','100')))
            self.level.set_draw_value(True)
            self.mini_level.set_adjustment(self.level.get_adjustment())
            self.level.connect('value-changed',lambda w:self.pref('volume',str(round(w.get_value()))))
            panel.append(label('Call playback volume (%)','caption'))
            panel.append(self.level)
            panel.append(label('Routing applies to identified call streams only. Use Sound for manual routing.','caption'))
            for key,title,default in [('auto','Apply audio choices during calls','1'),('transfer','Request laptop audio on answer','0'),('ring','Play an incoming ringtone','1'),('back','Play outgoing ringback','0'),('overlay','Show compact call window','1'),('quiet','Silence laptop alerts during detected meetings','1')]:
                toggle=Gtk.CheckButton(label=title)
                toggle.set_active(self.prefs.get(key,default)=='1')
                toggle.connect('toggled',lambda w,k=key:self.pref(k,'1' if w.get_active() else '0'))
                panel.append(toggle)
                self.prefs.setdefault(key,default)
            panel.append(label('Meeting detection checks named microphone streams. It never rejects calls.','caption'))
            row=box(False)
            row.append(button('Open local data',lambda:subprocess.Popen(['xdg-open',str(folder)])))
            row.append(button('Test ringtone',self.testtone))
            panel.append(row)
            self.traylabel=label('Tray · Starting…','caption')
            panel.append(self.traylabel)
            if DEMO:
                self.traylabel.set_text('Demo mode · Hardware and tray are disabled.')
                self.prefs.update(ring='0',back='0',transfer='0')
                return
            self.starttray()
            self.devices()
            self.sounds()
            GLib.timeout_add(1600,self.watch_audio)
            app.connect('shutdown',self.shutdown)
        def pref(self,key,value):
            self.prefs[key]=value
            with db:db.execute('INSERT OR REPLACE INTO preferences VALUES (?,?)',(key,value))
            self.applied=None
        def background(self,fn,callback=None):
            def work():
                try:r=fn()
                except Exception as e:GLib.idle_add(self.report,str(e)[:260])
                else:GLib.idle_add(callback or self.report,r)
            threading.Thread(target=work,daemon=True).start()
        def report(self,msg):
            self.message.set_text(str(msg))
        def devices(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            def fill(result):
                self.phones.remove_all()
                if PHONE:self.phones.append(PHONE,(result.get(PHONE) or ('','Current phone'))[1]+'   '+PHONE)
                for addr,(_,name,connected) in result.items():
                    if addr!=PHONE:self.phones.append(addr,name+'   '+addr)
                if PHONE:self.phones.set_active_id(PHONE)
                elif result:self.phones.set_active(0)
                else:self.report('Pair your phone in Linux Bluetooth settings, then select Find paired devices.')
            self.background(paired,fill)
        def choose(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            global PHONE
            addr=self.phones.get_active_id()
            if not addr or self.call or self.working or self.reading:
                return self.report('Wait until the call or current check finishes.')
            if addr!=PHONE:
                PHONE=addr
                self.pref('phone',PHONE)
                self.gateway=self.charge=None
                self.next_check=0
                self.last_num=''
                self.dial.set_sensitive(False)
                self.poll()
            self.report('Selected '+PHONE)
        def connect_device(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            if not PHONE:
                self.navigate('settings')
                return self.report('Choose your paired phone and click Use selected.')
            self.background(connect_phone)
        def sounds(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            def fill(options):
                self.syncing=True
                for widget,choices,key in zip((self.outputs,self.inputs),options,('speaker','mic')):
                    widget.remove_all()
                    for id_,name in choices:widget.append(id_ or 'default',name[:55])
                    selected=self.prefs.get(key,'') or 'default'
                    if selected.startswith('@DEFAULT_'):selected='default'
                    if not widget.set_active_id(selected):
                        widget.append(selected,'Unavailable · '+selected[:32])
                        widget.set_active_id(selected)
                self.syncing=False
            self.background(audio_devices,fill)
        def output_change(self,w,key):
            if not self.syncing:
                self.stoprecord()
                self.pref(key,('@DEFAULT_SOURCE@' if key=='mic' else '@DEFAULT_SINK@') if w.get_active_id()=='default' else w.get_active_id() or '')
        def watch_audio(self):
            if self.audiobusy:return True
            self.audiobusy=True
            prefs=self.prefs.copy()
            active=self.call if self.state=='active' else None
            def work():
                busy=False
                error=None
                applied=None
                try:
                    pair=streams()
                    busy=meeting(pair)
                    if active and self.call==active and self.state=='active':
                        rx,tx=call_streams(pair,PHONE)
                        signature=(active,tuple(x and x['index'] for x in (rx,tx)),tuple(sorted(prefs.items())))
                        recording=self.recorder
                        if recording and (not rx or not tx or tx.get('mute') or
                                (recording.bound and recording.bound!=(rx['index'],tx['index'],tx.get('source')))):
                            recording.stop.set()
                        if signature!=self.applied and (prefs['auto']=='1' or 'volume' in prefs):
                            route(pair,prefs if prefs['auto']=='1' else {'volume':prefs['volume']})
                            applied=signature
                            if not rx or not tx:error='Call stream missing. Use Sound to check manual routing.'
                except Exception as e:
                    if active:error='Audio check failed. Use Sound. '+str(e)[:90]
                    if self.recorder:self.recorder.stop.set()
                GLib.idle_add(finish,busy,error,applied)
            def finish(busy,error,applied):
                self.voip=busy
                self.audiobusy=False
                if applied:self.applied=applied
                if error:self.report(error)
            threading.Thread(target=work,daemon=True).start()
            return True
        def testtone(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            if not self.call:
                self.play('ring')
                GLib.timeout_add(1400,self.testend)
        def testend(self):
            if not self.call:self.play(None)
            return False
        def play(self,kind):
            if self.tone==kind:return
            if self.pulse:
                if GLib.MainContext.default().find_source_by_id(self.pulse):GLib.source_remove(self.pulse)
                self.pulse=0
            if self.player and self.player.poll() is None:self.player.terminate()
            self.player=None
            self.tone=kind
            if kind and not DEMO:
                try:
                    path=tone_file(kind)
                    def again():
                        if self.tone!=kind:return False
                        try:self.player=subprocess.Popen(['paplay',str(path)])
                        except OSError:
                            self.report('Install libpulse for ringtone playback.')
                            return False
                        return True
                    if again():
                        self.pulse=GLib.timeout_add(4100,again)
                except OSError as e:self.report(e)
            elif self.pulse:
                if GLib.MainContext.default().find_source_by_id(self.pulse):GLib.source_remove(self.pulse)
                self.pulse=0
        def silence(self):
            self.silenced=self.call
            self.play(None)
            self.report('Laptop ringtone silenced')
        def starttray(self):
            try:
                self.tray=subprocess.Popen([sys.executable,str(SCRIPT),'--tray'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            except OSError:
                self.traylabel.set_text('Tray unavailable')
                return
            def read():
                for line in self.tray.stdout:GLib.idle_add(self.tray_action,line.strip())
                GLib.idle_add(self.traylabel.set_text,'Tray unavailable · Check PyQt6 and your desktop tray host.')
            threading.Thread(target=read,daemon=True).start()
            self.traylabel.set_text('Tray · Grey offline, green ready, red in call')
        def tray_action(self,cmd):
            if cmd=='open':self.win.present()
            if cmd=='mini' and self.call:self.popup.present()
            if cmd=='connect':self.connect_device()
            if cmd=='answer' and self.state=='incoming':self.run('Answer')
            if cmd=='end' and self.call:self.run('Hangup')
            if cmd=='mute' and self.state=='active':self.run('Mute')
            if cmd=='quit' and not self.busy:app.quit()
        def tray_status(self,status):
            if self.tray and self.traystate!=status:
                self.traystate=status
                try:self.tray.stdin.write(status+'\n');self.tray.stdin.flush()
                except (OSError,ValueError):pass
        def shutdown(self,*_):
            for sid in getattr(self,"listeners",[]):self.session.signal_unsubscribe(sid)
            self.stoprecord()
            self.play(None)
            if self.tray:
                try:self.tray.stdin.close()
                except OSError:pass
            self.journal.update([],lost=True)
            db.close()
        def stoprecord(self):
            if self.recorder:self.recorder.stop.set()
        def record(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            if self.recorder:return self.stoprecord()
            if self.state!='active':return
            call=self.call
            dialog=Adw.MessageDialog.new(self.win,'Record this call?','Confirm everyone agrees. Saves call playback and the selected microphone as two channels in a local WAV. Other nearby sounds may be captured. Muting stops recording.')
            dialog.add_response('cancel','Cancel')
            dialog.add_response('go','Start recording')
            dialog.set_close_response('cancel')
            def accept(_,choice):
                if choice!='go' or call!=self.call or self.state!='active' or self.recorder:return
                recorder=self.recorder=Recording()
                self.rec.set_label('Stop recording')
                self.rec.add_css_class('destructive-action')
                def work():
                    try:msg=recorder.capture()
                    except Exception as exc:msg=str(exc)
                    GLib.idle_add(finished,msg)
                def finished(msg):
                    self.recorder=None
                    self.rec.set_label('Record')
                    self.rec.remove_css_class('destructive-action')
                    self.report(msg)
                threading.Thread(target=work,daemon=False).start()
            dialog.connect('response',accept)
            dialog.present()
        def make_popup(self):
            w=self.popup=Gtk.Window(application=app,title='HMD • Call',default_width=365,resizable=False)
            w.set_hide_on_close(True)
            panel=box()
            pad(panel,15)
            w.set_child(panel)
            self.face=Adw.Avatar(size=62,show_initials=True)
            panel.append(self.face)
            self.who=label('','title-2')
            self.clock=label()
            panel.append(self.who)
            panel.append(self.clock)
            self.mini_level=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,0,100,1)
            self.mini_level.set_tooltip_text('Call volume · adjust identified playback stream')
            self.mini_level.set_draw_value(True)
            panel.append(self.mini_level)
            self.minirow=row=box(False)
            self.pickup=button('Answer',lambda:self.run('Answer'),'suggested-action')
            self.hush=button('Silence',self.silence)
            self.minimute=button('Mute / live',lambda:self.run('Mute'))
            self.drop=button('End',lambda:self.run('Hangup'),'destructive-action')
            for b in (self.pickup,self.hush,self.minimute,self.drop):row.append(b)
            row.set_homogeneous(True)
            panel.append(row)
            foot=box(False)
            foot.set_homogeneous(True)
            foot.append(button('Audio devices',self.audio_panel))
            foot.append(button('Open dialer',self.win.present))
            panel.append(foot)
        def audio_panel(self):
            self.stack.set_visible_child_name('settings')
            self.win.present()
        def pin(self):
            if self.popup.get_visible() and shutil.which('wmctrl') and os.getenv('XDG_SESSION_TYPE')!='wayland':
                try:
                    xid=self.popup.get_surface().get_xid()
                    subprocess.Popen(['wmctrl','-i','-r',str(xid),'-b','add,above'])
                except (AttributeError,OSError):pass
            return False
        def avatar(self,avatar,n):
            avatar.set_text(self.names.get(n,n) or '?')
            avatar.set_custom_image(None)
            row=db.execute('SELECT picture FROM portraits WHERE number=?',(n,)).fetchone()
            if row:
                try:avatar.set_custom_image(Gdk.Texture.new_from_bytes(GLib.Bytes.new(row[0])))
                except (GLib.Error,ValueError,AttributeError):pass
        def display_call(self,p,n,state,who,timer):
            incoming=state=='incoming'
            silent=self.voip and self.prefs['quiet']=='1'
            new=p!=self.oldcall
            if new or state!='active':self.stoprecord()
            self.rec.set_visible(state=='active' or self.recorder is not None)
            self.mini_level.set_visible(state=='active')
            self.tray_status('call' if p else ('ready' if self.gateway else 'offline'))
            if new:
                self.epoch+=1
                self.applied=None
                self.silenced=None
                self.transfer_once=False
            if not p:
                self.play(None)
                if self.oldcall:
                    self.clock.set_text('Call ended')
                    self.clock.add_css_class('error')
                    self.minirow.set_visible(False)
                    epoch=self.epoch
                    def hide():
                        if self.epoch==epoch:self.popup.set_visible(False)
                        return False
                    GLib.timeout_add(1800,hide)
                self.oldcall=None
                return
            if new or self.who.get_text()!=who:self.avatar(self.face,n)
            self.oldcall=p
            self.who.set_text(who)
            self.clock.remove_css_class('error')
            self.clock.set_text(state.capitalize()+timer+('  ·  REC' if self.recorder else ''))
            self.minirow.set_visible(True)
            self.pickup.set_visible(incoming)
            self.hush.set_visible(incoming)
            self.minimute.set_visible(state=='active')
            self.drop.set_label('Decline' if incoming else 'End')
            if new and self.prefs['overlay']=='1' and not silent:
                self.popup.present()
                GLib.timeout_add(180,self.pin)
            tone=None
            if not silent and self.silenced!=p and not self.ending:
                if incoming and self.prefs['ring']=='1':tone='ring'
                if state=='alerting' and self.prefs['back']=='1':tone='back'
            self.play(tone)
        def tools(self,sms,net):
            self.rows=[]
            self.busy=False
            self.usbbuttons=[]
            self.progress=label('Sample data only' if DEMO else 'USB · Select PC Connecting on the HMD','caption')
            self.stack.get_parent().append(self.progress)
            self.progress.set_margin_bottom(10)
            def taskbutton(title,fn):
                b=button(title,lambda:self.startusb(fn),'suggested-action')
                self.usbbuttons.append(b)
                return b
            self.monitor_info=label('Temporarily enables stored SMS alerts and checks slot counts. Does not read messages. Keep USB connected until finished.','caption')
            sms.append(taskbutton('Test incoming SMS · 90 seconds',watch_sms))
            sms.append(self.monitor_info)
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
            if DEMO:
                if task is watch_sms:
                    self.monitor_info.set_text('Demo only · Simulated +CMTI received in phone memory')
                    return
                sample=[('Operator','Sample network'),('LTE registration','Home'),('LTE signal','RSRP -97 dBm'),('IMS registration','Registered'),('Packet service','Attached')]
                result=self.demo_data() if task is probe else sample if task is network else 'Demo mode · No USSD request sent'
                return self.finishusb(task,result,None)
            if self.busy:return
            self.busy=True
            if task is watch_sms:self.monitor_info.set_text("Preparing USB test… Wait for the send prompt.")
            for b in self.usbbuttons+[self.quit]:b.set_sensitive(False)
            self.progress.set_text('USB · Approve sudo if prompted. Keep the cable connected.')
            def worker():
                try:
                    if task is watch_sms:
                        result=monitor_worker(lambda text:GLib.idle_add(self.monitor_info.set_text,text))
                    else:result=usb_job(task)
                except Exception as e:
                    msg=str(e)
                    GLib.idle_add(self.finishusb,task,None,msg)
                else:GLib.idle_add(self.finishusb,task,result,None)
            threading.Thread(target=worker,daemon=False).start()
        def finishusb(self,task,result,error):
            self.busy=False
            for b in self.usbbuttons+[self.quit]:b.set_sensitive(True)
            if task is watch_sms:
                self.monitor_info.set_text(error or result)
                if not error and result.startswith('+CMTI received'):
                    app.send_notification('sms-test',Gio.Notification.new('HMD · Stored SMS indication received'))
            if error is not None:
                self.progress.set_text('USB · '+(error or 'Request failed'))
                return
            msg='Updated '+time.strftime('%H:%M:%S')
            if task is probe:
                self.rows,usage=result
                self.usage=usage
                self.thread=None
                self.last_sms=' · '+time.strftime('%H:%M')
                self.refresh_messages()
                msg+='  ·  '+usage+f'  ·  {sum(not r["text"] for r in self.rows)} without text'
                self.render()
            elif task is network:
                info=dict(result)
                self.signal='   ·   '.join(info.get(k,'—') for k in ('Operator','LTE signal','IMS registration'))+'   ·   '+time.strftime('%H:%M')
                self.overview()
                while self.stats.get_first_child(): self.stats.remove(self.stats.get_first_child())
                for name,value in result:
                    item=Adw.ActionRow(title=name,subtitle=GLib.markup_escape_text(value))
                    self.stats.append(item)
            else: msg=result
            self.progress.set_text(msg)
        def clearview(self):
            self.rows=[]
            self.thread=None
            self.usage='No SMS snapshot'
            self.last_sms=''
            self.refresh_messages()
            self.query.set_text('')
            self.render()
        def backup(self):
            try:
                dest=folder/time.strftime('read-sms-%Y%m%d-%H%M%S.json')
                with os.fdopen(os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w',encoding='utf8') as f:
                    json.dump(self.rows,f,ensure_ascii=False,indent=2)
                self.listfiles()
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
            if self.thread is None:return self.conversation_list(rows)
            sender=self.thread
            row=box(False)
            row.append(button('All conversations',self.back_threads))
            row.append(self.heading(self.names.get(sender,sender),'heading'))
            if re.fullmatch(r'\+?[0-9]{1,15}',sender):row.append(button('Open keypad',lambda:self.select(sender)))
            self.listing.append(row)
            rows=[r for r in rows if r['sender']==sender]
            self.count.set_text(f'{len(rows)} matches  ·  {len(self.rows)} loaded')
            self.more.set_visible(len(rows)>limit)
            for r in rows[:limit]:
                card=box()
                frame=card
                frame.add_css_class("bubble")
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
            if DEMO:return self.report("Demo mode · Hardware disabled")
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
        def book(self):
            if DEMO:return self.report("Demo mode · Hardware disabled")
            if not PHONE:return self.report('Select a phone in Settings first.')
            self.bookbtn.set_sensitive(False)
            self.report('Allow phonebook access on the phone if prompted.')
            addr=PHONE
            def work():
                try:result=import_book(addr)
                except Exception as exc:result='PBAP unavailable. '+str(exc)[:150]
                GLib.idle_add(done,result)
            def done(result):
                self.bookbtn.set_sensitive(True)
                if isinstance(result,str):return self.report(result)
                if addr!=PHONE:return self.report('Phone changed. Import discarded.')
                added=0
                with db:
                    for n,(name,picture) in result.items():
                        added+=db.execute('INSERT OR IGNORE INTO contacts VALUES(?,?)',(n,name)).rowcount
                        if picture:db.execute('INSERT OR IGNORE INTO portraits VALUES(?,?)',(n,picture))
                self.refresh()
                self.report(f'Imported {added} new numbers. Existing names kept.')
            threading.Thread(target=work,daemon=True).start()
        def portrait(self,n,avatar):
            dialog=Gtk.FileChooserNative.new('Select a local contact photo',self.win,Gtk.FileChooserAction.OPEN,'Choose','Cancel')
            def load(d,choice):
                if choice==Gtk.ResponseType.ACCEPT:
                    try:
                        f=Path(d.get_file().get_path())
                        if f.stat().st_size>3000000:raise ValueError('Choose a photo under 3 MB.')
                        data=f.read_bytes()
                        Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
                        self.edit('INSERT OR REPLACE INTO portraits VALUES (?,?)',(n,data))
                        self.avatar(avatar,n)
                    except Exception as exc:self.report(exc)
                d.destroy()
            dialog.connect('response',load)
            dialog.show()
        def context_menu(self,b,n):
            if not n:return
            popup=Gtk.Popover()
            opts=box()
            for title,fn in [('Open profile',self.profile),('Redial',self.call_number),('Edit in keypad',self.select)]:
                def run(fn=fn):
                    popup.popdown()
                    fn(n)
                opts.append(button(title,run))
            popup.set_child(opts)
            popup.set_parent(b)
            gesture=Gtk.GestureClick(button=3)
            gesture.connect('pressed',lambda *_:popup.popup())
            b.add_controller(gesture)
            b.connect('unrealize',lambda *_:popup.unparent() if popup.get_parent() else None)
        def call_number(self,n):
            self.select(n)
            if self.gateway and not self.call:self.run('Dial')
            else:self.report('Connect your phone and finish any current call first.')
        def profile(self,n):
            w=Gtk.Window(application=app,title='Contact',transient_for=self.win,default_width=390,default_height=520)
            content=box()
            pad(content,16)
            w.set_child(Gtk.ScrolledWindow(child=content,hscrollbar_policy=Gtk.PolicyType.NEVER))
            avatar=Adw.Avatar(size=85,show_initials=True)
            self.avatar(avatar,n)
            content.append(avatar)
            content.append(label(self.names.get(n,n) or 'Private','title-2'))
            content.append(label(n))
            if n:
                def edit():
                    self.name.set_text(self.names.get(n,''))
                    self.contactnum.set_text(n)
                    self.stack.set_visible_child_name('contacts')
                    self.name.grab_focus()
                    w.close()
                def dial():
                    w.close()
                    self.call_number(n)
                content.append(button('Call',dial,'suggested-action'))
                content.append(button('Edit or save contact',edit))
                if n in self.names:content.append(button('Choose photo',lambda:self.portrait(n,avatar)))
            content.append(label('Local calls','heading'))
            for num,kind,date,seconds in self.logs(n):
                content.append(label(kind+duration(seconds)+'   ·   '+date))
            w.present()
        def logs(self,n=None):
            sql='SELECT number,kind,stamp,seconds FROM calls LEFT JOIN details ON calls.rowid=details.id '
            return db.execute(sql+('WHERE number=? ' if n is not None else '')+'ORDER BY calls.rowid DESC',() if n is None else (n,))
        def people_view(self,*_):
            while self.people.get_first_child():self.people.remove(self.people.get_first_child())
            q=self.find.get_text().strip().casefold()
            for n,name in self.names.items():
                if q not in (name+' '+n).casefold():continue
                row=box(False)
                avatar=Adw.Avatar(size=38,show_initials=True)
                self.avatar(avatar,n)
                row.append(avatar)
                b=button(name[:24]+'  '+n,lambda n=n:self.profile(n))
                b.set_hexpand(True)
                row.append(b)
                row.append(button('Call',lambda n=n:self.call_number(n)))
                row.append(button('Remove',lambda n=n:self.remove_contact(n)))
                self.people.append(row)
        def remove_contact(self,n):
            with db:
                db.execute('DELETE FROM contacts WHERE number=?',(n,))
                db.execute('DELETE FROM portraits WHERE number=?',(n,))
            self.refresh()
        def clear_calls(self):
            if self.call:return self.report('Finish the call before clearing history.')
            dialog=Adw.MessageDialog.new(self.win,'Clear local history?','This also clears the shared v3 call history. Contacts and SMS are unaffected.')
            dialog.add_response('keep','Keep')
            dialog.add_response('clear','Clear history')
            dialog.set_close_response('keep')
            dialog.set_response_appearance('clear',Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect('response',lambda d,r:self.edit('DELETE FROM calls',()) if r=='clear' and not self.call else None)
            dialog.present()
        def refresh(self):
            self.names=dict(db.execute('SELECT number,name FROM contacts ORDER BY name COLLATE NOCASE'))
            self.people_view()
            self.overview()
            while self.history.get_first_child():self.history.remove(self.history.get_first_child())
            for i,(n,kind,date,seconds) in enumerate(self.logs()):
                if i>=100:break
                row=box(False)
                b=button((self.names.get(n,n) or 'Private')+'  ·  '+kind+duration(seconds)+'\n'+date,lambda n=n:self.profile(n))
                b.set_hexpand(True)
                self.context_menu(b,n)
                if kind=='Missed':b.add_css_class('error')
                row.append(b)
                if n:
                    row.append(button('Keypad',lambda n=n:self.select(n)))
                    row.append(button('Redial',lambda n=n:self.call_number(n)))
                self.history.append(row)
        def subscribe_calls(self):
            self.listeners=[]
            try:
                self.session=Gio.bus_get_sync(Gio.BusType.SESSION,None)
                for interface,signalname in ((OM,'InterfacesRemoved'),(OM,'InterfacesAdded'),
                    ('org.freedesktop.DBus.Properties','PropertiesChanged'),
                    ('org.ofono.VoiceCallManager','CallRemoved')):
                    self.listeners.append(self.session.signal_subscribe(SERVICE,interface,signalname,
                        None,None,Gio.DBusSignalFlags.NONE,self.on_call_event))
            except GLib.Error:
                self.report('Listening by polling only. Bluetooth event service unavailable.')
        def on_call_event(self,bus,sender,path,interface,member,params,*unused):
            data=params.unpack()
            ended=False
            if member=='PropertiesChanged':
                if data[0]!=CALL or 'State' not in data[1]:return
                target=path
                ended=data[1]['State']=='disconnected'
            elif member=='CallRemoved':
                target=data[0]
                ended=True
            else:
                target,interfaces=data
                if CALL not in interfaces:return
                ended=member=='InterfacesRemoved'
            self.revision+=1
            if ended and target in dict(self.current_calls):
                remaining=[entry for entry in self.current_calls if entry[0]!=target]
                self.show(self.gateway,self.transport,remaining)
            self.poll()
        def deliver(self,revision,data,err):
            self.reading=False
            if revision!=self.revision:
                self.poll()
            elif err:
                self.failed(err)
            else:
                self.show(*data)
            return False
        def repair(self):
            if DEMO or self.working or not self.call:return
            old=self.call
            addr=PHONE
            dialog=Adw.MessageDialog.new(self.win,'Reconnect the phone?',
                'Use this only after the handset shows the call has ended. All Bluetooth connections to this phone will briefly disconnect. No call will be dialled or hung up.')
            dialog.add_response('cancel','Cancel')
            dialog.add_response('go','Reconnect')
            dialog.set_close_response('cancel')
            def proceed(_,response):
                if response!='go' or self.working or self.call!=old or PHONE!=addr:return
                if self.state not in ('dialing','alerting'):return
                self.working=True
                self.repair_button.set_sensitive(False)
                self.report('Refreshing Bluetooth connection…')
                def reconnect():
                    try:
                        gateway,transport,calls=snapshot()
                        if calls and (len(calls)!=1 or calls[0][0]!=old or calls[0][1].get('State') not in ('dialing','alerting')):
                            raise ValueError('Call changed. Reconnect cancelled.')
                        if calls:
                            entry=paired().get(addr)
                            if not entry:raise ValueError('Phone no longer paired.')
                            if entry[2]:invoke(entry[0],'org.bluez.Device1','Disconnect',system=True)
                            time.sleep(1)
                            invoke(entry[0],'org.bluez.Device1','Connect',system=True)
                        msg='Call status refreshed.'
                    except Exception as exc:msg='Check Bluetooth settings and reconnect if needed. '+str(exc)
                    GLib.idle_add(finish,msg)
                def finish(msg):
                    self.repair_button.set_sensitive(True)
                    self.done(msg)
                threading.Thread(target=reconnect,daemon=True).start()
            dialog.connect('response',proceed)
            dialog.present()
        def run(self,method):
            if DEMO:return self.demo_action(method)
            if self.working:return
            if method in ('Mute','Hangup'):self.stoprecord()
            decline=method=='Hangup' and self.state=='incoming'
            self.working=True
            args=(method,self.gateway,self.call,self.number.get_text())
            if method=='Dial':self.last_num=args[-1]
            def worker():
                try:
                    result=action(*args)
                    if method=='Hangup':GLib.idle_add(self.hangup_ack,args[2])
                    if decline:GLib.idle_add(self.journal.reject,args[2])
                    msg=result if isinstance(result,str) else method+' requested'
                except Exception as e: msg=str(e)
                GLib.idle_add(self.done,msg)
            threading.Thread(target=worker,daemon=True).start()
        def hangup_ack(self,target):
            if target==self.call:
                self.ending=(target,time.monotonic())
                self.play(None)
        def done(self,msg):
            self.revision+=1
            self.working=False
            self.message.set_text(msg)
            self.poll()
        def poll(self):
            if DEMO:return False
            if not self.reading:
                self.reading=True
                revision=self.revision
                def worker():
                    try: data=snapshot()
                    except Exception as e:
                        GLib.idle_add(self.deliver,revision,None,str(e) or "Bluetooth error")
                        return
                    GLib.idle_add(self.deliver,revision,data,None)
                    if time.monotonic()>self.next_check:
                        try:self.charge=battery()
                        except Exception:self.charge=None
                        self.next_check=time.monotonic()+30

                threading.Thread(target=worker,daemon=True).start()
            return True
        def failed(self,msg):
            self.reading=False
            self.stoprecord()
            self.last_fail+=1
            if self.last_fail>=3:
                self.show(None,'offline',[])
            self.dial.set_sensitive(False)
            self.controls.set_visible(False)
            self.status.set_text('Telephony unavailable')
            self.status.set_tooltip_text(msg)
        def show(self,path,transport,calls):
            calls=[(p,d) for p,d in calls if d.get('State')!='disconnected']
            self.current_calls=calls
            self.transport=transport
            self.last_fail=0
            self.gateway=path
            charge='' if self.charge is None else f'  ·  {self.charge}%'
            self.status.set_text(('Bluetooth connected'+charge+'  ·  Audio '+transport) if path else ('Connect your phone via Bluetooth' if PHONE or DEMO else 'Select a paired phone in Settings'))
            self.dial.set_sensitive(bool(path and not calls))
            self.controls.set_visible(bool(calls))
            self.active_info.set_visible(bool(calls))
            changed=False
            try:changed=self.journal.update(calls,self.last_num,not path)
            except sqlite3.Error as exc:self.report('History unavailable: '+str(exc))
            p,d=calls[0] if calls else (None,{})
            state=d.get('State','')
            n=d.get('LineIdentification','') or (self.last_num if state in ('dialing','alerting') else '')
            incoming=state=='incoming'
            if p!=self.call:
                self.start=None
                self.call=p
            self.state=state
            if state=='active' and p in self.journal.live:self.start=self.journal.live[p][1]
            if not p or p!=self.oldcall or state=='active':self.ending=None
            self.repair_button.set_visible(not DEMO and state in ('dialing','alerting'))
            who=self.names.get(n,n) or 'Private number'
            if incoming and self.alert!=p:
                self.alert=p
            if incoming and self.oldcall!=p and not (self.voip and self.prefs['quiet']=='1'):
                note=Gio.Notification.new('Incoming call')
                note.set_body(who)
                note.set_priority(Gio.NotificationPriority.URGENT)
                if not DEMO:app.send_notification('ring',note)
                if self.prefs["overlay"]!="1":self.win.present()
            if not incoming and self.alert:
                self.alert=None
                if not DEMO:app.withdraw_notification('ring')
            if state=='active' and self.start is None:self.start=time.monotonic()
            elapsed=int(time.monotonic()-self.start) if self.start else 0
            timer=f'   {elapsed//60:02d}:{elapsed%60:02d}' if self.start else ''
            self.title.set_text(who if p else ('Ready to call' if path else 'Bluetooth offline'))
            self.detail.set_text(state.capitalize()+timer+('  ·  Recording' if self.recorder else '') if p else 'Bluetooth calling')
            self.answer.set_visible(incoming)
            self.end.set_label('Reject' if incoming else 'End')
            self.mute.set_visible(state=='active')
            self.audio.set_visible(state=='active' and transport=='idle')
            self.active_info.set_text(who+'   ·   '+state.capitalize()+timer)
            self.display_call(p,n,state,who,timer)
            if self.ending and self.ending[0]==p:
                self.play(None)
                hint='Ending…' if time.monotonic()-self.ending[1]<4 else 'Waiting for phone to confirm call ended'
                self.clock.set_text(hint)
                self.detail.set_text(hint)
                self.active_info.set_text(hint)
            if not p and changed:self.last_num=''
            if changed:
                try:self.refresh()
                except Exception as exc:self.report('Call history display failed: '+str(exc))
            if state=='active' and transport=='idle' and not self.transfer_once and self.prefs['transfer']=='1' and not self.working:
                self.transfer_once=True
                self.run('Activate')
            if self.voip and self.prefs['quiet']=='1':self.detail.set_text(self.detail.get_text()+'  ·  Meeting quiet mode')
    def activate(a):
        if not hasattr(a,'dialer'):a.dialer=Dialer()
        a.dialer.win.present()
    app.connect('activate',activate)
    app.run(sys.argv)
