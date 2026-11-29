"""Controlled non-root study batch. Screenshots/raw telemetry must remain ignored.

Requires Pillow for a local scene-template gate. Coordinates and template must be
verified on the target phone. This tool measures; it does not certify conditions.
"""
import argparse, base64, contextlib, hashlib, io, json, re, subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'host'))
import gameecho_unrooted as u
from gameecho_device import shell, test_device
ROOT=Path(__file__).resolve().parents[1]
APP='dev.gameecho.poc'
# Initialized once from validated command-line arguments.
ADB=SERIAL=GAME=OUT=ARGS=None
def sh(command):return shell(ADB,SERIAL,command)
def snap(path):path.write_bytes(subprocess.check_output([ADB,'-s',SERIAL,'exec-out','screencap -p'],timeout=20))
def check_scene(path):
    from PIL import Image
    a=Image.open(ARGS.scene_template).convert('RGB');b=Image.open(path).convert('RGB')
    if a.size!=b.size:raise RuntimeError('Wrong scene orientation')
    box=tuple(ARGS.scene_roi)
    expected=[max(rgb)-min(rgb)<45 and min(rgb)>170 for rgb in a.crop(box).getdata()]
    observed=[max(rgb)-min(rgb)<60 and min(rgb)>150 for rgb in b.crop(box).getdata()]
    if not sum(expected):raise RuntimeError('Scene template ROI contains no white label pixels')
    coverage=sum(x and y for x,y in zip(expected,observed))/sum(expected)
    if coverage<0.8:raise RuntimeError('Character attributes label missing: '+str(coverage))
    return coverage
def measure(label,package):
    stop=threading.Event();errors=[]
    def keepalive():
        while not stop.is_set():
            try:sh('input tap %d %d' % tuple(ARGS.keepalive_xy))
            except Exception as e:errors.append(str(e));return
            stop.wait(1)
    thread=threading.Thread(target=keepalive);thread.start()
    try:
        time.sleep(5)
        snap(OUT/(label+'-before.png'))
        scene_before=check_scene(OUT/(label+'-before.png')) if package==GAME else None
        output=OUT/(label+'.json')
        with contextlib.redirect_stdout(io.StringIO()):
            u.capture(argparse.Namespace(adb=ADB,serial=SERIAL,package=package,output=str(output),
                                        seconds=ARGS.seconds,interval=1,layer=None,kgsl=False))
        snap(OUT/(label+'-after.png'))
        scene_after=check_scene(OUT/(label+'-after.png')) if package==GAME else None
        record=json.loads(output.read_text(encoding='utf-8'))
        summary=record['summary'];frames=summary['surface']
        print(json.dumps({'label':label,'cpu_s_per_s':summary['cpu_seconds_per_second'],'fps':frames.get('fps'),'frame_p95_ms':frames.get('interval_p95_ms'),'input_errors':errors}),flush=True)
        if errors:raise RuntimeError('Keepalive failed')
        (OUT/(label+'-gate.json')).write_text(json.dumps({'scene_before':scene_before,'scene_after':scene_after,'input_errors':errors,'capture_sha256':hashlib.sha256(output.read_bytes()).hexdigest()},indent=2),encoding='utf-8')
        return record
    finally:stop.set();thread.join(timeout=20)
def main():
    global ADB,SERIAL,GAME,OUT,ARGS
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('label');p.add_argument('--profile');p.add_argument('--repeats',type=int,default=3)
    p.add_argument('--adb',default='adb');p.add_argument('--serial',required=True)
    p.add_argument('--game-package',default='com.miHoYo.GenshinImpact')
    p.add_argument('--game-activity',default='com.miHoYo.GetMobileInfo.MainActivity')
    p.add_argument('--output-dir',required=True);p.add_argument('--scene-template')
    p.add_argument('--scene-roi',type=int,nargs=4,default=[350,170,455,220])
    p.add_argument('--scene-open-xy',type=int,nargs=2,default=[2200,50])
    p.add_argument('--keepalive-xy',type=int,nargs=2,default=[900,200])
    p.add_argument('--seconds',type=int,choices=range(2,31),default=30)
    args=p.parse_args();receipt={};settings={}
    if not re.fullmatch(r'[A-Za-z0-9_-]+',args.label):p.error('Use a simple unique batch label')
    for value in [args.game_package,args.game_activity]:
        if not re.fullmatch(r'[A-Za-z0-9_.]+',value):p.error('Invalid Android package/activity')
    if not 1<=args.repeats<=10:p.error('Repeats must be 1-10')
    if not args.profile and not args.scene_template:p.error('Reference requires a locally verified scene template')
    ADB,SERIAL,GAME,OUT,ARGS=args.adb,args.serial,args.game_package,Path(args.output_dir),args
    OUT.mkdir(parents=True,exist_ok=True)
    if list(OUT.glob(args.label+'-*')):p.error('Batch label already used; preserve independent evidence')
    try:
        with test_device(ADB,SERIAL,receipt):
            for key in ['screen_brightness','screen_brightness_mode']:
                settings[key]=sh('settings get system '+key).strip()
            try:
                sh('settings put system screen_brightness_mode 0');sh('settings put system screen_brightness 128')
                sh('input keyevent KEYCODE_WAKEUP');sh('wm dismiss-keyguard')
                if not args.profile:
                    sh('am force-stop '+APP)
                    sh('am start -W -n '+GAME+'/'+args.game_activity)
                    time.sleep(20)
                    snap(OUT/(args.label+'-setup.png'))
                    try:check_scene(OUT/(args.label+'-setup.png'))
                    except RuntimeError:sh('input tap %d %d' % tuple(args.scene_open_xy))
                    for _ in range(45):
                        sh('input tap %d %d' % tuple(ARGS.keepalive_xy));time.sleep(1)
                for i in range(args.repeats):
                    label=args.label+'-'+str(i+1)
                    if args.profile:
                        sh('am force-stop '+APP)
                        raw=Path(args.profile).read_bytes()
                        import gameecho_model
                        gameecho_model.validate_profile(json.loads(raw))
                        if json.loads(raw)['duration_ns'] < (args.seconds+12)*1000000000:
                            raise ValueError('Profile must cover capture plus twelve seconds for startup and screenshots')
                        subprocess.run([ADB,'-s',SERIAL,'shell','-T',"run-as "+APP+" sh -c 'mkdir -p files && rm -f files/latest-result.json && base64 -d > files/profile.json'"],input=base64.b64encode(raw),check=True,timeout=20)
                        sh('am start -W -n '+APP+'/.MainActivity --ez load_private_profile true --ez autorun true')
                        measure(label,APP)
                        for _ in range(40):
                            r=subprocess.run([ADB,'-s',SERIAL,'exec-out','run-as '+APP+' cat files/latest-result.json'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
                            try:d=json.loads(r.stdout)
                            except ValueError:time.sleep(.5);continue
                            if d['profile_sha256']!=hashlib.sha256(raw).hexdigest():
                                raise RuntimeError('Runtime profile hash mismatch')
                            (OUT/(label+'-runtime.json')).write_text(json.dumps(d,indent=2),encoding='utf-8')
                            if not d['complete']:raise RuntimeError('Replay did not complete')
                            break
                        else:raise RuntimeError('Runtime report missing')
                        sh('am force-stop '+APP)
                    else:
                        measure(label,GAME)
                    if i+1<args.repeats:time.sleep(3)
            finally:
                errors=[]
                commands=['am force-stop '+APP,'input keyevent KEYCODE_HOME']
                commands += ['settings delete system '+key if value=='null' else 'settings put system '+key+' '+value for key,value in settings.items()]
                for command in commands:
                    try:sh(command)
                    except Exception as exc:errors.append(str(exc))
                restored={}
                for key,value in settings.items():
                    try:
                        observed=sh('settings get system '+key).strip()
                        restored[key]=observed
                        if observed!=value:errors.append('Setting not restored: '+key)
                    except Exception as exc:errors.append(str(exc))
                receipt['restored_settings']=restored
                receipt['restore_errors']=errors
                if errors:raise RuntimeError('Test/settings cleanup failed: '+repr(errors))
    finally:
        (OUT/(args.label+'-cleanup.json')).write_text(json.dumps(receipt,indent=2),encoding='utf-8')
        print('Cleanup:',receipt,flush=True)
if __name__=='__main__':main()
