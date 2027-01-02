using System;
using System.IO;
using System.Drawing;
using System.Windows.Forms;
using System.Diagnostics;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Text;
using System.ComponentModel;
using System.Security.Cryptography;

// A thrown ownership error is distinct from an ordinary nonzero import exit.
// It may mean an owned probe is still running: never repair or launch then.
internal sealed class ChildExitUnconfirmedException : InvalidOperationException {
    internal ChildExitUnconfirmedException(string message,Exception inner=null):base(message,inner){}
}

// The full probes are injected so the exact sequencing can be tested without
// spawning Python, touching a runtime, or launching any UI.
internal static class StartupPreflight {
    sealed class Outcome<T> {
        public T Value;
        public Exception Error;
        public bool Settled=true;
    }
    static Outcome<T> Capture<T>(Func<T> action){
        try{return new Outcome<T>{Value=action()};}
        catch(ChildExitUnconfirmedException e){return new Outcome<T>{Error=e,Settled=false};}
        // The process adapters below must turn any unconfirmed ownership
        // exception into ChildExitUnconfirmedException before returning.
        catch(Exception e){return new Outcome<T>{Error=e};}
    }
    static void RequireSettled<T>(Outcome<T> result){
        if(!result.Settled)throw new ChildExitUnconfirmedException(
            "Проверка окружения ещё может работать. Не изменяю окружение и не запускаю приложение.",result.Error);
    }
    static Task<Outcome<T>> Begin<T>(Func<T> action){
        return Task.Factory.StartNew(()=>Capture(action),CancellationToken.None,
            TaskCreationOptions.LongRunning,TaskScheduler.Default);
    }
    internal static bool Enabled(string value){
        // Validation beta is opt-in. Unset, zero, unknown and explicit off
        // retain the original sequential startup.
        value=(value??"").Trim().ToLowerInvariant();
        return value=="1"||value=="true"||value=="on";
    }
    internal static bool ShouldOverlap(string value,string mode,bool pythonExists,bool pythonwExists){
        return Enabled(value)&&pythonExists&&pythonwExists;
    }
    internal static bool TryReady<T>(Func<bool> ready,Func<T> chooseQt,bool overlap,out T choice) where T:class {
        choice=null;
        if(!overlap)return ready(); // caller selects UI only after a valid Ready
        Task<Outcome<bool>> dependency=null;
        Task<Outcome<T>> graphics=null;
        try{
            dependency=Begin(ready);
            graphics=Begin(chooseQt);
        }catch{
            // If scheduling the second worker failed the first may already
            // own a process; wait and then fail instead of starting another.
            if(dependency!=null)dependency.Wait();
            if(graphics!=null)graphics.Wait();
            throw;
        }
        Task.WaitAll(dependency,graphics); // both tasks ended; verify ownership separately
        var r=dependency.Result;
        var q=graphics.Result;
        RequireSettled(r);RequireSettled(q);
        if(r.Error!=null)throw new InvalidOperationException("Проверка Python завершилась ошибкой.",r.Error);
        if(!r.Value)return false; // ignore a speculative Qt result/settled error
        if(q.Error!=null)throw new InvalidOperationException("Проверка Qt завершилась ошибкой.",q.Error);
        if(q.Value==null)throw new InvalidOperationException("Проверка Qt не вернула режим.");
        choice=q.Value;
        return true;
    }
}
// Probe timeout is not evidence of a broken Qt installation. Keep the same
// owned verifier alive for a bounded grace period; never rerun the full hash.
internal enum QtProbeState { Available, Unavailable, TimedOut }
internal static class QtStartupPolicy {
    internal const int InitialWaitMs=10000;
    internal const int GraceWaitMs=35000;
    internal static bool WaitForProbe(Func<int,bool> wait,Action grace){
        if(wait(InitialWaitMs))return true;
        grace();
        return wait(GraceWaitMs);
    }
    internal static string FailureReason(QtProbeState state,string invalid,string timeout){
        return state==QtProbeState.TimedOut?timeout:invalid;
    }
    internal static string MissingModernBackend {get{return "unavailable";}}
}
// Full, independently built CPython sidecar. The index is inside the embedded
// payload, NOT supplied by the runtime folder itself. No installer or pip here.
internal static class PortablePython {
    internal const string Folder="python-runtime-3.12-x64", Index="portable-python.tsv";
    static readonly System.Text.RegularExpressions.Regex Hash=new System.Text.RegularExpressions.Regex("^[a-f0-9]{64}$");
    static readonly System.Text.RegularExpressions.Regex Part=new System.Text.RegularExpressions.Regex("^[A-Za-z0-9_.+ -]{1,180}$");
    static readonly System.Text.RegularExpressions.Regex Device=new System.Text.RegularExpressions.Regex(@"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)",System.Text.RegularExpressions.RegexOptions.IgnoreCase);
    const int MaxFiles=24000,MaxIndex=8*1024*1024;
    const long MaxBytes=1200L*1024*1024;
    static Exception Refuse(){return new InvalidOperationException("Portable Python sidecar is missing or failed integrity verification. Re-extract the complete archive.");}
    internal static bool Present(string p){
        try{File.GetAttributes(p);return true;}catch(FileNotFoundException){return false;}catch(DirectoryNotFoundException){return false;}
    }
    static bool Ordinary(string p,bool directory){
        var attr=File.GetAttributes(p);
        return (attr&FileAttributes.ReparsePoint)==0 && ((attr&FileAttributes.Directory)!=0)==directory;
    }
    static string Rooted(string p){
        var full=Path.GetFullPath(p);var drive=Path.GetPathRoot(full);
        if(String.IsNullOrEmpty(drive)||drive.Length!=3||new DriveInfo(drive).DriveType!=DriveType.Fixed)throw Refuse();
        for(var parent=new DirectoryInfo(full);parent!=null;parent=parent.Parent)
            if(!Ordinary(parent.FullName,true))throw Refuse();
        return full;
    }
    static bool Relative(string s){
        if(String.IsNullOrEmpty(s)||s.Length>520||s.StartsWith("/")||s.EndsWith("/"))return false;
        foreach(var p in s.Split('/'))if(!Part.IsMatch(p)||p=="."||p==".."||p.EndsWith(".")||p.EndsWith(" ")||Device.IsMatch(p))return false;
        return true;
    }
    sealed class Row { internal string Sha;internal long Size; }
    internal static string Resolve(string launcherDirectory,string payloadDirectory){
        string runtime=Path.Combine(launcherDirectory,Folder),index=Path.Combine(payloadDirectory,Index);
        bool exists=Present(runtime),indexed=Present(index);
        if(!exists&&!indexed)return null; // unmodified pre-portable releases
        if(!exists||!indexed)throw Refuse();
        try{
            runtime=Rooted(runtime);Rooted(payloadDirectory);
            if(!Ordinary(index,false)||new FileInfo(index).Length<1||new FileInfo(index).Length>MaxIndex)throw Refuse();
            var rows=new System.Collections.Generic.Dictionary<string,Row>(StringComparer.OrdinalIgnoreCase);
            var folders=new System.Collections.Generic.HashSet<string>(StringComparer.OrdinalIgnoreCase);long total=0;
            foreach(var line in File.ReadAllLines(index,new UTF8Encoding(false,true))){
                string[] p=line.Split('\t');long size;
                if(p.Length!=3||!Hash.IsMatch(p[0])||!Int64.TryParse(p[1],System.Globalization.NumberStyles.None,System.Globalization.CultureInfo.InvariantCulture,out size)||size<0||size>MaxBytes||!Relative(p[2])||rows.ContainsKey(p[2])||rows.Count>=MaxFiles)throw Refuse();
                total+=size;if(total>MaxBytes)throw Refuse();
                rows.Add(p[2],new Row{Sha=p[0],Size=size});
                for(int i=p[2].IndexOf('/');i>=0;i=p[2].IndexOf('/',i+1))folders.Add(p[2].Substring(0,i));
            }
            foreach(var required in new[]{"python.exe","pythonw.exe","python312.dll","Lib/os.py","Lib/tkinter/__init__.py","DLLs/_tkinter.pyd","tcl/tcl8.6/init.tcl","Lib/site-packages/numpy/__init__.py","Lib/site-packages/PIL/Image.py","Lib/site-packages/sounddevice.py","Lib/site-packages/pyautogui/__init__.py","Lib/site-packages/pyperclip/__init__.py","Lib/site-packages/websocket/__init__.py","Lib/site-packages/psutil/__init__.py","Lib/site-packages/pycaw/__init__.py","Lib/site-packages/comtypes/__init__.py"})
                if(!rows.ContainsKey(required))throw Refuse();
            if(rows.ContainsKey("pyvenv.cfg")||rows.ContainsKey("python312._pth")||rows.ContainsKey("python._pth"))throw Refuse();
            foreach(var f in folders)if(rows.ContainsKey(f))throw Refuse();
            var seen=new System.Collections.Generic.HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var pending=new System.Collections.Generic.Stack<string>();pending.Push("");
            using(var sha=SHA256.Create())while(pending.Count>0){
                var rel=pending.Pop();var path=rel==""?runtime:Path.Combine(runtime,rel.Replace('/','\\'));
                if(!Ordinary(path,true))throw Refuse();
                foreach(var leaf in Directory.EnumerateFileSystemEntries(path)){
                    var name=Path.GetFileName(leaf);var key=rel==""?name:rel+"/"+name;
                    if(!Relative(key))throw Refuse();
                    if(folders.Contains(key)){if(!Ordinary(leaf,true))throw Refuse();pending.Push(key);}
                    else{
                        Row row;if(!rows.TryGetValue(key,out row)||!seen.Add(key)||!Ordinary(leaf,false))throw Refuse();
                        using(var stream=new FileStream(leaf,FileMode.Open,FileAccess.Read,FileShare.Read)){
                            if(stream.Length!=row.Size||BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant()!=row.Sha)throw Refuse();
                        }
                    }
                }
            }
            if(seen.Count!=rows.Count)throw Refuse();
            return Path.Combine(runtime,"python.exe");
        }catch(Exception){throw Refuse();}
    }
}

class StartWindow : Form {
    readonly string requestedMode, modeSource;
    readonly RestartHandoff restartHandoff;
    string launcherHash;
    // This launcher never installs optional Qt. The existing base dependencies stay unchanged.
    sealed class UiChoice {
        public readonly string Mode, QtPath, Source, QtManifest;
        public UiChoice(string mode,string path,string source,string manifest=null){Mode=mode;QtPath=path;Source=source;QtManifest=manifest;}
    }
    enum StartResult { Ready, Exited, TimedOut, ProfileBusy, ProfileUnavailable, BackendMismatch }
    Label stage=new Label(), detail=new Label();
    Panel fill=new Panel();
    string root=Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"),"Jarvis");
    string dir,log,portablePython;
    volatile bool publicQtSetupActive;
    readonly CancellationTokenSource publicQtSetupCancel=new CancellationTokenSource();
    readonly object logGate=new object();
    public StartWindow(string mode,string source,RestartHandoff handoff=null){
        requestedMode=mode; modeSource=source; restartHandoff=handoff;
        Text="JARVIS   •   0.1.14.11";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedSingle; MaximizeBox=false;
        ClientSize=new Size(510,198);
        BackColor=Color.FromArgb(10,21,37); ForeColor=Color.White;
        var title=new Label{Text="J A R V I S",Font=new Font("Segoe UI",17,FontStyle.Bold),ForeColor=Color.LightSkyBlue};
        title.SetBounds(29,19,430,43);
        stage.Font=new Font("Segoe UI",11);stage.SetBounds(30,70,450,29);
        var track=new Panel{BackColor=Color.FromArgb(33,55,81)};
        track.SetBounds(32,111,446,6);fill.BackColor=Color.FromArgb(89,190,255);
        fill.SetBounds(0,0,1,6);track.Controls.Add(fill);
        detail.SetBounds(30,132,450,49);detail.ForeColor=Color.LightSteelBlue; detail.AutoEllipsis=true;
        detail.Font=new Font("Segoe UI",9);
        Controls.AddRange(new Control[]{title,stage,track,detail});
        FormClosing+=delegate(object sender,FormClosingEventArgs e){
            if(publicQtSetupActive){e.Cancel=true;publicQtSetupCancel.Cancel();stage.Text="\u041e\u0442\u043c\u0435\u043d\u0430 \u043f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u043a\u0438 Qt";detail.Text="\u0414\u043e\u0436\u0434\u0438\u0442\u0435\u0441\u044c \u0437\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0438\u044f \u0437\u0430\u0434\u0430\u0447\u0438.";}
        };
        Shown+=async delegate {
            try {await Task.Run((Action)Launch);}
            catch(OperationCanceledException){MessageBox.Show(this,"\u041f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u043a\u0430 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u0430. \u0417\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0435 JARVIS \u0441\u043d\u043e\u0432\u0430.",Text,MessageBoxButtons.OK,MessageBoxIcon.Information);}
            catch(Exception ex){MessageBox.Show(this,ex.Message+"\n\nЖурнал: "+log,Text,MessageBoxButtons.OK,MessageBoxIcon.Error);}
            Close();
        };
    }
    void Report(int n,string text,string note){
        if(IsDisposed)return;
        BeginInvoke((Action)delegate{stage.Text=text;detail.Text=note;fill.Width=446*n/100;});
    }
    void AppendLog(string text){
        lock(logGate){File.AppendAllText(log,text);}
    }
    void TryAppendLog(string text){
        // Async pipe callbacks and new metrics must not terminate startup.
        try{AppendLog(text);}catch(Exception){}
    }
    static bool ConfirmedExit(Process process){
        if(process==null)return false;
        try{return process.WaitForExit(0);}
        catch(Exception){return false;}
    }
    static bool KnownNoChildStartFailure(Exception error){
        // With UseShellExecute=false these ordinary CreateProcess failures
        // are known not to have created a child (e.g. missing py.exe).
        var win=error as Win32Exception;
        if(win==null)return false;
        switch(win.NativeErrorCode){
            case 2: case 3: case 193: case 216:
                return true;
            default:return false;
        }
    }
    static bool DefinitelyUnassociated(Process process){
        // Hold the Process instance before Start, rather than waiting for a
        // static Start return that might be lost in a post-spawn exception.
        if(process==null)return true;
        try{var ignored=process.Id;return false;}
        catch(InvalidOperationException){return true;}
        catch(Exception){return false;}
    }
    static ChildExitUnconfirmedException OwnershipError(Exception error){
        return new ChildExitUnconfirmedException(
            "Не удалось подтвердить завершение проверки или установки. Не изменяю окружение и не запускаю JARVIS.",error);
    }
    void AttachLifecycleContext(ProcessStartInfo si,string backend){
        foreach(string key in new[]{"JARVIS_LAUNCHER_PROTOCOL","JARVIS_LAUNCHER_EXE","JARVIS_LAUNCHER_SHA256","JARVIS_LAUNCHER_PID","JARVIS_UI_REQUESTED_MODE","JARVIS_RESTART_HANDOFF_PROTOCOL"})
            si.EnvironmentVariables.Remove(key);
        if(backend==null)return;
        try{
            string exe=Path.GetFullPath(Application.ExecutablePath);
            if(launcherHash==null){
                using(var sha=SHA256.Create())using(var input=File.OpenRead(exe))
                    launcherHash=BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
            }
            int pid; using(var own=Process.GetCurrentProcess())pid=own.Id;
            si.EnvironmentVariables["JARVIS_LAUNCHER_EXE"]=exe;
            si.EnvironmentVariables["JARVIS_LAUNCHER_SHA256"]=launcherHash;
            si.EnvironmentVariables["JARVIS_LAUNCHER_PID"]=pid.ToString(System.Globalization.CultureInfo.InvariantCulture);
            si.EnvironmentVariables["JARVIS_UI_REQUESTED_MODE"]=requestedMode;
            si.EnvironmentVariables["JARVIS_LAUNCHER_PROTOCOL"]="launcher-context-v1";
#if JARVIS_VERIFIED_RESTART_HANDOFF
            si.EnvironmentVariables["JARVIS_RESTART_HANDOFF_PROTOCOL"]="restart-handoff-v1";
#endif
        }catch(Exception error){
            si.EnvironmentVariables.Remove("JARVIS_LAUNCHER_PROTOCOL");
            si.EnvironmentVariables.Remove("JARVIS_RESTART_HANDOFF_PROTOCOL");
            TryAppendLog("Lifecycle context unavailable: "+error.GetType().Name+"\r\n");
        }
    }
    Process Spawn(string exe,string args,bool pipe,string backend=null,string qtPath=null,bool autoRetry=false,bool startImmediately=true,string rendererReason=null,string qtManifest=null){
        var si=new ProcessStartInfo(exe,args){WorkingDirectory=dir,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=pipe,RedirectStandardError=pipe};
        Payload.ConfigurePython(si,root,Assembly.GetExecutingAssembly().ManifestModule.ModuleVersionId);
        si.EnvironmentVariables["PYTHONUTF8"]="1";
        si.EnvironmentVariables.Remove("JARVIS_PORTABLE_RUNTIME");
        si.EnvironmentVariables.Remove("JARVIS_PORTABLE_COMTYPES_CACHE");
        if(portablePython!=null && String.Equals(Path.GetDirectoryName(exe),Path.GetDirectoryName(portablePython),StringComparison.OrdinalIgnoreCase)){
            foreach(string key in new[]{"PYTHONHOME","PYTHONPATH","PYTHONUSERBASE","PYTHONSTARTUP","PYTHONEXECUTABLE","TCL_LIBRARY","TK_LIBRARY"})si.EnvironmentVariables.Remove(key);
            si.EnvironmentVariables["PYTHONNOUSERSITE"]="1";
            si.EnvironmentVariables["JARVIS_PORTABLE_RUNTIME"]="1";
            si.EnvironmentVariables["JARVIS_PORTABLE_COMTYPES_CACHE"]=Path.Combine(si.EnvironmentVariables["PYTHONPYCACHEPREFIX"],"comtypes");
        }
        AttachLifecycleContext(si,backend);
        if(backend!=null){
            // Only alter the actual child process environment, never global/user settings.
            si.EnvironmentVariables["JARVIS_UI_BACKEND"]=backend;
            si.EnvironmentVariables.Remove("JARVIS_QT_PATH");
            si.EnvironmentVariables.Remove("JARVIS_UI_AUTO_RETRY");
            si.EnvironmentVariables.Remove("JARVIS_UI_SELECTION_REASON");
            si.EnvironmentVariables.Remove("JARVIS_QT_MANIFEST");
            if(!String.IsNullOrEmpty(rendererReason))si.EnvironmentVariables["JARVIS_UI_SELECTION_REASON"]=rendererReason;
            if(!String.IsNullOrEmpty(qtManifest))si.EnvironmentVariables["JARVIS_QT_MANIFEST"]=qtManifest;
            if(!String.IsNullOrEmpty(qtPath))si.EnvironmentVariables["JARVIS_QT_PATH"]=qtPath;
            if(autoRetry)si.EnvironmentVariables["JARVIS_UI_AUTO_RETRY"]="1";
        }
        if(pipe)si.StandardOutputEncoding=si.StandardErrorEncoding=Encoding.UTF8;
        return startImmediately?Process.Start(si):new Process{StartInfo=si};
    }
    bool Run(string exe,string args){
        Process p=null;
        bool exited=false,attempted=false,started=false;
        try{
            p=Spawn(exe,args,true,startImmediately:false);
            attempted=true;
            if(!p.Start())throw OwnershipError(null);
            started=true;
            DataReceivedEventHandler read=delegate(object sender,DataReceivedEventArgs e){
                if(String.IsNullOrWhiteSpace(e.Data))return;
                TryAppendLog(e.Data+"\r\n");
                if(args.Contains("pip")){
                    try{Report(73,"Установка библиотек Python",e.Data.Trim());}
                    catch(InvalidOperationException){}
                }
            };
            p.OutputDataReceived+=read;p.ErrorDataReceived+=read;
            p.BeginOutputReadLine();p.BeginErrorReadLine();
            // The existing synchronous full import / installer wait remains.
            p.WaitForExit();exited=true;
            return p.ExitCode==0;
        }catch(ChildExitUnconfirmedException){throw;}
        catch(Exception e){
            if(attempted&&!exited&&!ConfirmedExit(p)){
                // Only narrow CreateProcess-no-image failures on a definitely
                // unassociated handle are eligible for normal fallback.
                if(started||!DefinitelyUnassociated(p)||!KnownNoChildStartFailure(e))
                    throw OwnershipError(e);
            }
            // Never terminate installer/Ready or touch an uncertain runtime.
            TryAppendLog(e.Message+"\r\n");return false;
        }finally{
            if(p!=null){try{p.Dispose();}catch(Exception){}}
        }
    }
    void PreparePublicQt(string py,string launcherDirectory){
        string sidecar=Path.Combine(launcherDirectory,"qt-runtime-6.8.3");
        if(PortablePython.Present(sidecar))return; // existing ChooseUi still fully verifies it
        string script=Path.Combine(dir,"jarvis","public_qt_setup.py");
        if(!File.Exists(script))throw new InvalidOperationException("Public Qt preparer is absent from the verified payload.");
        string args="-I -B \""+script+"\" --root \""+launcherDirectory+"\" --allow-download";
        Process process=null;bool started=false,settled=false;publicQtSetupActive=true;
        try{
            Report(49,"\u041f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u043a\u0430 Qt","\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u043d\u044b\u0445 \u043a\u043e\u043c\u043f\u043e\u043d\u0435\u043d\u0442\u043e\u0432. \u0417\u0430\u043a\u0440\u044b\u0442\u0438\u0435 \u043e\u043a\u043d\u0430 \u043e\u0442\u043c\u0435\u043d\u044f\u0435\u0442 \u043f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u043a\u0443.");
            process=Spawn(py,args,true,startImmediately:false);if(!process.Start())throw OwnershipError(null);started=true;
            DataReceivedEventHandler progress=delegate(object sender,DataReceivedEventArgs e){
                if(String.IsNullOrEmpty(e.Data)||e.Data.Length>256)return;
                var m=System.Text.RegularExpressions.Regex.Match(e.Data,@"^\{\s*""phase""\s*:\s*""(qt_download|qt_extract|qt_reuse|qt_ready)""\s*,\s*""done""\s*:\s*(\d{1,12})\s*,\s*""total""\s*:\s*(\d{1,12})\s*\}$");
                long done,total;if(!m.Success||!Int64.TryParse(m.Groups[2].Value,out done)||!Int64.TryParse(m.Groups[3].Value,out total)||done<0||total<0||done>total||total>500L*1024*1024)return;
                if(m.Groups[1].Value=="qt_ready"){Report(82,"Qt \u0433\u043e\u0442\u043e\u0432","\u0426\u0435\u043b\u043e\u0441\u0442\u043d\u043e\u0441\u0442\u044c \u0438\u043d\u0442\u0435\u0440\u0444\u0435\u0439\u0441\u0430 \u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u0430.");return;}
                int fraction=total==0?0:(int)(100L*done/total);
                string title=m.Groups[1].Value=="qt_download"?"\u0417\u0430\u0433\u0440\u0443\u0437\u043a\u0430 Qt":m.Groups[1].Value=="qt_reuse"?"\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0438 \u043f\u0435\u0440\u0435\u043d\u043e\u0441 Qt":"\u0420\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u043a\u0430 \u0438 \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 Qt";
                Report(50+fraction*30/100,title,(done/(1024.0*1024)).ToString("0.0",System.Globalization.CultureInfo.InvariantCulture)+" / "+(total/(1024.0*1024)).ToString("0.0",System.Globalization.CultureInfo.InvariantCulture)+" MB");
            };
            process.OutputDataReceived+=progress;process.ErrorDataReceived+=delegate(object sender,DataReceivedEventArgs e){};
            process.BeginOutputReadLine();process.BeginErrorReadLine();
            var timer=Stopwatch.StartNew();
            while(!process.WaitForExit(200)){
                if(publicQtSetupCancel.IsCancellationRequested||timer.Elapsed>TimeSpan.FromMinutes(12)){
                    // Only our dedicated, no-child stdlib installer process.
                    try{process.Kill();}catch(InvalidOperationException){}
                    if(!process.WaitForExit(5000))throw OwnershipError(null);
                    settled=true;
                    if(publicQtSetupCancel.IsCancellationRequested)throw new OperationCanceledException();
                    throw new IOException("\u0417\u0430\u0433\u0440\u0443\u0437\u043a\u0430 Qt \u043d\u0435 \u0437\u0430\u0432\u0435\u0440\u0448\u0438\u043b\u0430\u0441\u044c. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0441\u043e\u0435\u0434\u0438\u043d\u0435\u043d\u0438\u0435 \u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u0437\u0430\u043f\u0443\u0441\u043a.");
                }
            }
            process.WaitForExit();settled=true;
            if(process.ExitCode!=0||!PortablePython.Present(sidecar))throw new IOException("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u0438\u0442\u044c Qt. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0441\u043e\u0435\u0434\u0438\u043d\u0435\u043d\u0438\u0435 \u0438 \u0441\u0432\u043e\u0431\u043e\u0434\u043d\u043e\u0435 \u043c\u0435\u0441\u0442\u043e, \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u0437\u0430\u043f\u0443\u0441\u043a.");
        }finally{
            publicQtSetupActive=false;
            if(process!=null){if(started&&!settled&&!ConfirmedExit(process))throw OwnershipError(null);process.Dispose();}
        }
    }
    bool Ready(string py){
        var elapsed=Stopwatch.StartNew();
        bool ready=false;
        string outcome="unavailable";
        try{
            if(portablePython!=null && String.Equals(py,portablePython,StringComparison.OrdinalIgnoreCase)){
                const string code="import os,sys,struct,tkinter,numpy,PIL.Image,sounddevice,pyautogui,pyperclip,websocket,psutil,pycaw,comtypes; root=os.path.normcase(os.path.realpath(os.path.dirname(sys.executable))); assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 and os.path.normcase(os.path.realpath(sys.prefix))==root and os.path.normcase(os.path.realpath(sys.base_prefix))==root; assert all(os.path.commonpath([root,os.path.normcase(os.path.realpath(m.__file__))])==root for m in [tkinter,numpy,PIL.Image,sounddevice,pyautogui,pyperclip,websocket,psutil,pycaw,comtypes]); assert all(os.path.commonpath([root,os.path.normcase(os.path.realpath(p))])==root for p in sys.path if p)";
                ready=Run(py,"-I -B -c \""+code+"\"");
            }else{
            ready=File.Exists(py)&&File.Exists(Path.Combine(Path.GetDirectoryName(py),"pythonw.exe"))&&Run(py,"-c \"import sys,struct;assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8;import tkinter,numpy,PIL.Image,sounddevice,pyautogui,pyperclip,websocket,psutil,pycaw\"");
            }
            outcome=ready?"ok":"unavailable";
            return ready;
        }catch(ChildExitUnconfirmedException){
            outcome="unconfirmed";throw;
        }catch(Exception){
            outcome="error";throw;
        }finally{
            TryAppendLog("Ready dependency probe: "+outcome+" ("+elapsed.ElapsedMilliseconds+" ms)\r\n");
        }
    }
    bool TryReadyAndChoice(string py,out UiChoice choice){
        // Never speculate for a missing interpreter or
        // opt-out/default sequential beta launch. A failed Ready discards Qt.
        bool pythonExists=File.Exists(py),pythonwExists=File.Exists(Path.Combine(Path.GetDirectoryName(py),"pythonw.exe"));
        bool parallel=StartupPreflight.ShouldOverlap(Environment.GetEnvironmentVariable("JARVIS_STARTUP_PARALLEL"),
            requestedMode,pythonExists,pythonwExists);
        string strategy=parallel?"parallel-full":
            (!pythonExists||!pythonwExists)?"runtime-missing-sequential":"opt-out-sequential";
        var elapsed=Stopwatch.StartNew();
        string outcome="error";
        try{
            bool ready=StartupPreflight.TryReady(()=>Ready(py),()=>ChooseUi(py),parallel,out choice);
            outcome=ready?"ok":"unavailable";
            return ready;
        }catch(ChildExitUnconfirmedException){
            outcome="unconfirmed";throw;
        }finally{
            // Parallel measurement includes both probes, sequential only Ready.
            TryAppendLog("Dependency/Qt preflight strategy="+strategy+" result="+outcome+" ("+elapsed.ElapsedMilliseconds+" ms)\r\n");
        }
    }
    static bool ValidMode(string value){
        return value=="auto"||value=="qt";
    }
    static string RequestMode(string[] args,string environment,out string source){
        string chosen=null;
        foreach(string arg in args){
            if(!arg.StartsWith("--ui=",StringComparison.OrdinalIgnoreCase))continue;
            string value=arg.Substring(5).Trim().ToLowerInvariant();
            if(!ValidMode(value))throw new ArgumentException("Доступен только Qt NEXUS: --ui=qt или --ui=auto.");
            if(chosen!=null&&chosen!=value)throw new ArgumentException("Указаны противоречивые параметры --ui.");
            chosen=value;
        }
        if(chosen!=null){source="argument";return chosen;}
        string inherited=(environment??"").Trim().ToLowerInvariant();
        if(inherited.Length==0){source="default";return "auto";}
        if(ValidMode(inherited)){source="environment";return inherited;}
        source="invalid-environment";return "auto";
    }
    static bool QtFilesPresent(string site){
        if(String.IsNullOrEmpty(site))return false;
        try{
            return File.Exists(Path.Combine(site,"PySide6","QtCore.pyd"))&&
                   File.Exists(Path.Combine(site,"PySide6","QtGui.pyd"))&&
                   File.Exists(Path.Combine(site,"PySide6","QtWidgets.pyd"))&&
                   File.Exists(Path.Combine(site,"PySide6","QtQuick.pyd"))&&
                   File.Exists(Path.Combine(site,"PySide6","QtOpenGLWidgets.pyd"))&&
                   File.Exists(Path.Combine(site,"PySide6","plugins","platforms","qwindows.dll"))&&
                   Directory.Exists(Path.Combine(site,"shiboken6"));
        }catch(ArgumentException){return false;}
    }
    static string FullPathOrNull(string value){
        if(String.IsNullOrWhiteSpace(value))return null;
        try{return Path.GetFullPath(value.Trim());}
        catch(ArgumentException){return null;}
        catch(NotSupportedException){return null;}
        catch(PathTooLongException){return null;}
    }
    QtProbeState ProbeQt(string py,string site,string manifest,string source){
        if(!QtFilesPresent(site)){
            AppendLog("Qt probe "+source+": files missing\r\n");
            return QtProbeState.Unavailable;
        }
        // Run the source-payload verifier in the existing owned disposable
        // isolated probe. Pass paths by child environment, not shell quoting.
        // No installer, network or global environment change is performed.
        const string code="import os,runpy,sys; s=os.environ['JARVIS_QT_PROBE_SCRIPT']; sys.argv=[s,'probe','--site',os.environ['JARVIS_QT_PROBE_SITE']]; m=os.environ.get('JARVIS_QT_PROBE_MANIFEST'); sys.argv.extend(['--manifest',m]) if m else None; runpy.run_path(s,run_name='__main__')";
        var si=new ProcessStartInfo(py,"-I -B -c \""+code+"\""){
            WorkingDirectory=dir,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardOutput=true,RedirectStandardError=true
        };
        si.EnvironmentVariables["PYTHONUTF8"]="1";
        si.EnvironmentVariables["JARVIS_QT_PROBE_SCRIPT"]=Path.Combine(dir,"jarvis","qt_runtime.py");
        si.EnvironmentVariables["JARVIS_QT_PROBE_SITE"]=site;
        si.EnvironmentVariables.Remove("JARVIS_QT_PROBE_MANIFEST");
        si.EnvironmentVariables.Remove("JARVIS_QT_PATH");
        si.EnvironmentVariables.Remove("JARVIS_QT_MANIFEST");
        si.EnvironmentVariables.Remove("JARVIS_UI_AUTO_RETRY");
        if(!String.IsNullOrEmpty(manifest))si.EnvironmentVariables["JARVIS_QT_PROBE_MANIFEST"]=manifest;
        Process probe=null;
        var elapsed=Stopwatch.StartNew();
        bool exited=false,attempted=false,started=false;
        try{
            probe=new Process{StartInfo=si};
            attempted=true;
            if(!probe.Start())throw OwnershipError(null);
            started=true;
            // Drain both pipes without retaining import diagnostics or user paths.
            probe.OutputDataReceived+=delegate(object sender,DataReceivedEventArgs e){};
            probe.ErrorDataReceived+=delegate(object sender,DataReceivedEventArgs e){};
            probe.BeginOutputReadLine();probe.BeginErrorReadLine();
            if(!QtStartupPolicy.WaitForProbe(ms=>probe.WaitForExit(ms),()=>{
                TryAppendLog("Qt probe "+source+": slow; waiting up to "+QtStartupPolicy.GraceWaitMs+" ms more for the same verifier\r\n");
            })){
                // Only the disposable Qt probe may be terminated. Never kill
                // the actual app, Ready, or dependency installation.
                try{probe.Kill();}catch(InvalidOperationException){}
                catch(Win32Exception){}
                if(!probe.WaitForExit(2000))throw OwnershipError(null);
                exited=true;
                AppendLog("Qt probe "+source+": timed out after bounded grace ("+elapsed.ElapsedMilliseconds+" ms)\r\n");
                return QtProbeState.TimedOut;
            }
            exited=true;
            bool ok=probe.ExitCode==0;
            AppendLog("Qt probe "+source+": "+(ok?"ok":"unavailable")+" ("+elapsed.ElapsedMilliseconds+" ms)\r\n");
            return ok?QtProbeState.Available:QtProbeState.Unavailable;
        }catch(ChildExitUnconfirmedException){throw;}
        catch(Exception e){
            if(!attempted){
                TryAppendLog("Qt probe "+source+": could not start\r\n");return QtProbeState.Unavailable;
            }
            if(!exited&&!ConfirmedExit(probe)){
                if(started||!DefinitelyUnassociated(probe)||!KnownNoChildStartFailure(e))
                    throw OwnershipError(e);
                TryAppendLog("Qt probe "+source+": could not start\r\n");return QtProbeState.Unavailable;
            }
            // A confirmed-exit unexpected error remains an error (not proof
            // of Qt availability). Speculative failures are discarded only
            // when full Ready failed.
            throw;
        }finally{
            if(probe!=null){try{probe.Dispose();}catch(Exception){}}
        }
    }
    UiChoice UnavailableQt(string source){
        // Qt NEXUS is the only available interface.
        return new UiChoice(QtStartupPolicy.MissingModernBackend,null,source);
    }
    UiChoice ChooseUi(string py){
        string target="qt";
        if(portablePython!=null && !Directory.Exists(Path.Combine(Path.GetDirectoryName(Application.ExecutablePath),"qt-runtime-6.8.3")))return UnavailableQt("qt-sidecar-invalid");
        var explicitValue=portablePython==null?Environment.GetEnvironmentVariable("JARVIS_QT_PATH"):null;
        if(!String.IsNullOrWhiteSpace(explicitValue)){
            var explicitSite=FullPathOrNull(explicitValue);
            var manifestValue=Environment.GetEnvironmentVariable("JARVIS_QT_MANIFEST");
            var explicitManifest=FullPathOrNull(manifestValue);
            if(explicitSite==null||(!String.IsNullOrWhiteSpace(manifestValue)&&!File.Exists(explicitManifest)))
                return UnavailableQt("qt-explicit-invalid");
            var explicitProbe=ProbeQt(py,explicitSite,explicitManifest,"explicit-path");
            if(explicitProbe==QtProbeState.Available)
                return new UiChoice(target,explicitSite,"explicit-path",explicitManifest);
            return UnavailableQt(QtStartupPolicy.FailureReason(explicitProbe,"qt-explicit-invalid","qt-explicit-timeout"));
        }
        // A deliberately installed sidecar is authoritative. Do not ignore its
        // missing/tampered manifest or a timed-out verifier by selecting another runtime.
        var sidecarRoot=Path.Combine(Path.GetDirectoryName(Application.ExecutablePath),"qt-runtime-6.8.3");
        if(Directory.Exists(sidecarRoot)){
            var sidecarSite=Path.Combine(sidecarRoot,"site-packages");
            var manifest=Path.Combine(sidecarRoot,"manifest.json");
            if(!File.Exists(manifest))return UnavailableQt("qt-sidecar-invalid");
            var sidecarProbe=ProbeQt(py,sidecarSite,manifest,"managed-sidecar");
            if(sidecarProbe==QtProbeState.Available)
                return new UiChoice(target,sidecarSite,"managed-sidecar",manifest);
            return UnavailableQt(QtStartupPolicy.FailureReason(sidecarProbe,"qt-sidecar-invalid","qt-sidecar-timeout"));
        }
        var baseSite=Path.GetFullPath(Path.Combine(Path.GetDirectoryName(py),"..","Lib","site-packages"));
        var baseProbe=ProbeQt(py,baseSite,null,"base-venv");
        if(baseProbe==QtProbeState.Available)return new UiChoice(target,baseSite,"base-venv");
        if(baseProbe==QtProbeState.TimedOut)return UnavailableQt("qt-base-timeout");
        // Existing developer runtime remains a local-only escape when the base
        // runtime is definitively unavailable, not when verification timed out.
        var sibling=FullPathOrNull(Path.Combine(Path.GetDirectoryName(Application.ExecutablePath),"..","renderer-lab-0.1.54","qt-venv","Lib","site-packages"));
        if(sibling!=null&&!String.Equals(sibling,baseSite,StringComparison.OrdinalIgnoreCase)){
            var siblingProbe=ProbeQt(py,sibling,null,"sibling-runtime");
            if(siblingProbe==QtProbeState.Available)return new UiChoice(target,sibling,"sibling-runtime");
            if(siblingProbe==QtProbeState.TimedOut)return UnavailableQt("qt-sibling-timeout");
        }
        return UnavailableQt("qt-unavailable");
    }
    string ReadReadyBackend(string path){
        try{
            if(new FileInfo(path).Length>64)return "unknown";
            string actual=File.ReadAllText(path).Trim().ToLowerInvariant();
            return actual=="qt"?actual:(actual.Length==0?"legacy-marker":"unknown");
        }catch(IOException){return "unknown";}
        catch(UnauthorizedAccessException){return "unknown";}
    }
    StartResult StartUi(string py,UiChoice choice,bool autoRetry){
        var token=Guid.NewGuid().ToString("N");
        var ready=Path.Combine(dir,"ready-"+token);
        var elapsed=Stopwatch.StartNew();
        AppendLog("UI launch requested="+requestedMode+" selected="+choice.Mode+" source="+choice.Source+"\r\n");
        using(var app=Spawn(Path.Combine(Path.GetDirectoryName(py),"pythonw.exe"),"main.py --ready="+token,false,choice.Mode,choice.QtPath,autoRetry,rendererReason:choice.Source,qtManifest:choice.QtManifest)){
            for(int i=0;i<600;i++){
                if(File.Exists(ready)){
                    string actual=ReadReadyBackend(ready);
                    File.Delete(ready);
                    AppendLog(dir+" UI ready PID "+app.Id+" backend="+actual+" ("+elapsed.ElapsedMilliseconds+" ms)\r\n");
                    return actual==choice.Mode?StartResult.Ready:StartResult.BackendMismatch;
                }
                if(app.WaitForExit(100)){
                    // The process is confirmed stopped. A late marker means it did reach UI ready,
                    // so do not retry another renderer just because it then exited.
                    if(File.Exists(ready)){
                        string actual=ReadReadyBackend(ready);
                        File.Delete(ready);
                        AppendLog("UI ready then exited backend="+actual+"\r\n");
                        return actual==choice.Mode?StartResult.Ready:StartResult.BackendMismatch;
                    }
                    AppendLog("UI exited before ready backend="+choice.Mode+" code="+app.ExitCode+"\r\n");
                    // Only classify a confirmed exit after checking for late readiness.
                    if(app.ExitCode==73)return StartResult.ProfileBusy;
                    if(app.ExitCode==74)return StartResult.ProfileUnavailable;
                    return StartResult.Exited;
                }
            }
            AppendLog("UI timeout backend="+choice.Mode+"; process not terminated\r\n");
            return StartResult.TimedOut;
        }
    }
    void Launch(){
        if(restartHandoff!=null)restartHandoff.WaitForPrevious();
        Directory.CreateDirectory(root);
        log=Path.Combine(root,"launcher-061-6.log");
        using(Payload.Enter(root)){
            LaunchExclusive();
        }
    }
    void LaunchExclusive(){
        // Public package model receipt is only a startup performance hint.
        // The actual Qwen/TinyASR runtime retains its full hash checks.
        if(PublicModelBootstrap.NeedsSetup(Path.GetDirectoryName(Application.ExecutablePath)))
            throw new InvalidOperationException("Downloaded model cache changed. Run JARVIS again to verify setup.");
        AppendLog(DateTime.Now+" JARVIS 0.1.14.11 requested="+requestedMode+" source="+modeSource+"\r\n");
        var asm=Assembly.GetExecutingAssembly();
        dir=Path.Combine(root,"versions","0.1.14.11-"+asm.ManifestModule.ModuleVersionId.ToString("N").Substring(0,10));
        Report(4,"Подготовка приложения","Проверка файлов JARVIS");
        dir=Payload.Ensure(asm,dir,Report);
        Report(48,"Проверка Python 3.12","Библиотеки интерфейса и звука");
        portablePython=PortablePython.Resolve(Path.GetDirectoryName(Application.ExecutablePath),dir);
        if(portablePython==null)throw new InvalidOperationException("Public archive is incomplete; extract the full portable runtime.");
        var py=portablePython;
        PreparePublicQt(py,Path.GetDirectoryName(Application.ExecutablePath));
        UiChoice choice;
        if(!TryReadyAndChoice(py,out choice))throw new InvalidOperationException("Portable Python dependency probe failed. Re-extract the complete archive.");
        Report(90,"Выбор интерфейса","Проверка доступного графического окружения");
        // In sequential mode or after repair, no speculative choice exists.
        // The repair branch still performs the original full Ready check.
        if(choice==null)choice=ChooseUi(py);
        if(choice.Mode=="unavailable"&&choice.Source.EndsWith("-timeout",StringComparison.Ordinal))
            throw new InvalidOperationException("Проверка современного интерфейса Qt не завершилась за 45 секунд. Это не означает повреждение файлов. Закройте лишние программы и повторите запуск (Start.cmd).");
        if(choice.Mode=="unavailable")
            throw new InvalidOperationException("Qt NEXUS 6.8.3 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u0439 Qt runtime (\""+choice.Source+"\").");
        Report(92,"Открытие JARVIS","Графический интерфейс Qt NEXUS");
        // A failed Qt launch remains an explicit failure.
        var result=StartUi(py,choice,false);
        if(result==StartResult.Ready)return;
        if(result==StartResult.BackendMismatch)
            throw new InvalidOperationException("\u0413\u0440\u0430\u0444\u0438\u0447\u0435\u0441\u043a\u0438\u0439 \u0440\u0435\u0436\u0438\u043c \u0434\u043e\u0447\u0435\u0440\u043d\u0435\u0433\u043e \u043f\u0440\u043e\u0446\u0435\u0441\u0441\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d. \u041d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439\u0442\u0435 \u0432\u0442\u043e\u0440\u043e\u0439 \u044d\u043a\u0437\u0435\u043c\u043f\u043b\u044f\u0440; \u043f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0436\u0443\u0440\u043d\u0430\u043b.");
        if(result==StartResult.ProfileBusy){
            MessageBox.Show(this,"Профиль JARVIS занят. Проверьте значок в трее.",Text,MessageBoxButtons.OK,MessageBoxIcon.Information);
            return;
        }
        if(result==StartResult.ProfileUnavailable)
            throw new Exception("Не удалось проверить доступ к профилю JARVIS. Запуск остановлен.");
        if(result==StartResult.TimedOut)
            throw new Exception("Окно пока не появилось. Процесс запущен. Проверьте jarvis.log.");
        throw new Exception("Приложение завершилось при запуске. См. "+Path.Combine(root,"jarvis.log")+"");
    }
    [STAThread] static void Main(string[] args){
        Application.EnableVisualStyles();
        // Portable launch never creates or rewrites a Desktop shortcut.
        // The separately consented public Setup wrapper owns installation.
        string source;
        try{
            string mode=RequestMode(args,Environment.GetEnvironmentVariable("JARVIS_UI_BACKEND"),out source);
            var handoff=RestartHandoff.Parse(args);
#if !JARVIS_VERIFIED_RESTART_HANDOFF
            if(handoff!=null)throw new InvalidOperationException("\u0411\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u044b\u0439 \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a \u0432 \u044d\u0442\u043e\u0439 \u0441\u0431\u043e\u0440\u043a\u0435 \u0435\u0449\u0451 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d.");
#endif
            string launcherDirectory=Path.GetDirectoryName(Application.ExecutablePath);
            PublicModelBootstrap.RequirePackage(launcherDirectory);
            if(PublicModelBootstrap.NeedsSetup(launcherDirectory)){
                using(var setup=new BootstrapForm((progress,cancel)=>PublicModelBootstrap.Ensure(launcherDirectory,progress,cancel))){
                    if(setup.ShowDialog()!=DialogResult.OK)return;
                }
                if(PublicModelBootstrap.NeedsSetup(launcherDirectory))
                    throw new InvalidOperationException("Model setup was not completed. Retry without launching JARVIS.");
            }
            Application.Run(new StartWindow(mode,source,handoff));
        }catch(ArgumentException ex){
            MessageBox.Show(ex.Message,"JARVIS",MessageBoxButtons.OK,MessageBoxIcon.Error);
        }catch(InvalidOperationException ex){
            MessageBox.Show(ex.Message,"JARVIS",MessageBoxButtons.OK,MessageBoxIcon.Error);
        }
    }
}
