using System;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Collections.Generic;
using System.Reflection;
using System.Globalization;
using System.Threading;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using System.Drawing;
using System.Text.RegularExpressions;

// Setup.exe owns only the public version directory and its own shortcut.
// Archive/manifest pins are generated from the approved public ZIP at build time.
internal static class PublicInstall {
    internal const string Marker=".jarvis-public-install-v1";
    internal const string LauncherArgs="--ui=qt";
    const long MaxArchive=2113929216L,MaxUnpacked=3221225472L,MaxEntry=512L*1024*1024;
    const int MaxFiles=24000,MaxManifest=8*1024*1024;
    static readonly Regex HashPattern=new Regex("^[a-f0-9]{64}$");
    static readonly Regex Device=new Regex(@"^(CON|PRN|AUX|NUL|COM[1-9\u00B9\u00B2\u00B3]|LPT[1-9\u00B9\u00B2\u00B3])(?:\.|$)",RegexOptions.IgnoreCase);
    internal sealed class Row {internal string Name,Sha;internal long Size;}
    internal sealed class Spec {
        internal string Version,ArchiveSha,ManifestSha,Launcher;
        internal long ArchiveBytes,UnpackedBytes;
        internal int Entries;
    }
    internal sealed class Result {internal string Directory,Launcher;internal bool Existing;}
    internal interface ShortcutBackend {bool Matches(string shortcut,string target,string working,string args);void Write(string shortcut,string target,string working,string args);}
    static string Hex(byte[] hash){return BitConverter.ToString(hash).Replace("-","").ToLowerInvariant();}
    internal static string Sha(Stream stream,CancellationToken cancel){
        using(var h=SHA256.Create()){var buffer=new byte[1024*1024];int n;while((n=stream.Read(buffer,0,buffer.Length))!=0){cancel.ThrowIfCancellationRequested();h.TransformBlock(buffer,0,n,buffer,0);}h.TransformFinalBlock(new byte[0],0,0);cancel.ThrowIfCancellationRequested();return Hex(h.Hash);}
    }
    static bool Exists(string path){try{File.GetAttributes(path);return true;}catch(FileNotFoundException){return false;}catch(DirectoryNotFoundException){return false;}}
    static void Ordinary(string path,bool directory){
        FileAttributes attr=File.GetAttributes(path);
        if((attr&(FileAttributes.ReparsePoint|FileAttributes.Device))!=0||((attr&FileAttributes.Directory)!=0)!=directory)throw new InvalidOperationException("Redirected or nonordinary install path refused.");
    }
    static void DirectoryChain(string path,bool create){
        var d=new DirectoryInfo(path);if(d.Parent!=null)DirectoryChain(d.Parent.FullName,create);
        if(!Exists(d.FullName)){if(!create)throw new DirectoryNotFoundException("Install directory missing.");Directory.CreateDirectory(d.FullName);}
        Ordinary(d.FullName,true);
    }
    internal static bool SafeName(string name){
        if(String.IsNullOrEmpty(name)||name.Length>520||name.StartsWith("/",StringComparison.Ordinal)||name.EndsWith("/",StringComparison.Ordinal))return false;
        string[] parts=name.Split('/');if(parts.Length>24)return false;
        foreach(string p in parts){
            if(String.IsNullOrEmpty(p)||p.Length>180||p=="."||p==".."||p.EndsWith(".",StringComparison.Ordinal)||p.EndsWith(" ",StringComparison.Ordinal)||Device.IsMatch(p))return false;
            foreach(char c in p)if(Char.IsControl(c)||"\\:*?\"<>|".IndexOf(c)>=0)return false;
        }
        return true;
    }
    static string Under(string root,string name){
        if(!SafeName(name))throw new InvalidDataException("Unsafe archive path.");
        string path=Path.GetFullPath(Path.Combine(root,name.Replace('/',Path.DirectorySeparatorChar)));
        if(!path.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("Archive escaped its destination.");
        return path;
    }
    static void ValidateSpec(Spec s){
        if(s==null||s.Version!="0.1.14.11"||!HashPattern.IsMatch(s.ArchiveSha??"")||!HashPattern.IsMatch(s.ManifestSha??"")
            ||s.ArchiveBytes<=0||s.ArchiveBytes>MaxArchive||s.UnpackedBytes<=0||s.UnpackedBytes>MaxUnpacked||s.Entries<1||s.Entries>MaxFiles
            ||s.Launcher!="JARVIS_0.1.14.11.exe")throw new InvalidDataException("Invalid installer pins.");
    }
    internal static Dictionary<string,Row> Manifest(Stream manifest,Spec s,CancellationToken cancel){
        ValidateSpec(s);
        using(var buffer=new MemoryStream()){
            var bytes=new byte[16384];int n;while((n=manifest.Read(bytes,0,bytes.Length))!=0){cancel.ThrowIfCancellationRequested();if(buffer.Length+n>MaxManifest)throw new InvalidDataException("Oversized installer manifest.");buffer.Write(bytes,0,n);}
            buffer.Position=0;if(Sha(buffer,cancel)!=s.ManifestSha)throw new InvalidDataException("Installer manifest integrity failed.");
            string text=new UTF8Encoding(false,true).GetString(buffer.ToArray());
            var rows=new Dictionary<string,Row>(StringComparer.OrdinalIgnoreCase);var folders=new HashSet<string>(StringComparer.OrdinalIgnoreCase);long sum=0;
            var lines=text.Replace("\r\n","\n").Split('\n');
            for(int i=0;i<lines.Length;i++){
                string line=lines[i];if(i==lines.Length-1&&line=="")continue;
                string[] fields=line.Split('\t');long size;
                if(fields.Length!=3||!Int64.TryParse(fields[0],NumberStyles.None,CultureInfo.InvariantCulture,out size)||size<0||size>MaxEntry
                   ||!HashPattern.IsMatch(fields[1])||!SafeName(fields[2])||String.Equals(fields[2],Marker,StringComparison.OrdinalIgnoreCase)
                   ||rows.ContainsKey(fields[2])||rows.Count>=MaxFiles)throw new InvalidDataException("Invalid installer file manifest.");
                string name=fields[2];rows.Add(name,new Row{Name=name,Sha=fields[1],Size=size});
                for(int slash=name.IndexOf('/');slash>=0;slash=name.IndexOf('/',slash+1))folders.Add(name.Substring(0,slash));
                checked{sum+=size;}if(sum>MaxUnpacked)throw new InvalidDataException("Oversized install contents.");
            }
            foreach(string folder in folders)if(rows.ContainsKey(folder))throw new InvalidDataException("Conflicting archive file and directory.");
            if(rows.Count!=s.Entries||sum!=s.UnpackedBytes||!rows.ContainsKey(s.Launcher)||rows[s.Launcher].Name!=s.Launcher||rows[s.Launcher].Size<64)
                throw new InvalidDataException("Installer manifest does not match pins.");
            return rows;
        }
    }
    static string MarkerText(Spec s){return "JARVIS-NEXUS-PUBLIC-INSTALL-1\n"+s.Version+"\n"+s.ArchiveSha+"\n"+s.ManifestSha+"\n";}
    static bool MatchesFile(string file,Row row,CancellationToken cancel){
        Ordinary(file,false);if(new FileInfo(file).Length!=row.Size)return false;
        using(var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read,1024*1024,FileOptions.SequentialScan))return Sha(stream,cancel)==row.Sha;
    }
    static void CheckExisting(string directory,Dictionary<string,Row> rows,Spec s,CancellationToken cancel,Action<int,string> progress){
        DirectoryChain(directory,false);string marker=Under(directory,Marker);
        Ordinary(marker,false);if(new FileInfo(marker).Length>1024||File.ReadAllText(marker,new UTF8Encoding(false,true))!=MarkerText(s))throw new InvalidOperationException("Existing directory is not this exact installed public version. It was left unchanged.");
        int done=0;foreach(var row in rows.Values){cancel.ThrowIfCancellationRequested();string path=Under(directory,row.Name);DirectoryChain(Path.GetDirectoryName(path),false);
            if(!MatchesFile(path,row,cancel))throw new InvalidOperationException("Existing installation differs from the approved package. It was left unchanged.");
            if(progress!=null&&++done%16==0)progress((int)(100L*done/rows.Count),"\u041f\u0440\u043e\u0432\u0435\u0440\u044f\u0435\u043c \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u043d\u0443\u044e \u0432\u0435\u0440\u0441\u0438\u044e");
        }
    }
    static void Extract(Stream archive,string stage,Dictionary<string,Row> rows,Spec s,CancellationToken cancel,Action<int,string> progress){
        if(!archive.CanSeek||archive.Length!=s.ArchiveBytes)throw new InvalidDataException("Embedded public archive size mismatch.");
        archive.Position=0;if(Sha(archive,cancel)!=s.ArchiveSha)throw new InvalidDataException("Embedded public archive SHA-256 mismatch.");
        archive.Position=0;long total=0;int count=0;var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        using(var zip=new ZipArchive(archive,ZipArchiveMode.Read,true)){
            if(zip.Entries.Count!=rows.Count)throw new InvalidDataException("Unexpected embedded archive entries.");
            foreach(var entry in zip.Entries){
                cancel.ThrowIfCancellationRequested();Row row;
                if(!SafeName(entry.FullName)||!rows.TryGetValue(entry.FullName,out row)||row.Name!=entry.FullName||!seen.Add(entry.FullName)||entry.Length!=row.Size)
                    throw new InvalidDataException("Archive entry does not match approved manifest.");
                // Never use ExtractToDirectory; exact regular output files only.
                var attr=typeof(ZipArchiveEntry).GetProperty("ExternalAttributes");if(attr!=null){int flags=(int)attr.GetValue(entry,null);if(((flags>>16)&0xf000)==0xa000)throw new InvalidDataException("Symbolic-link archive entry refused.");}
                string output=Under(stage,row.Name);DirectoryChain(Path.GetDirectoryName(output),true);
                using(var input=entry.Open())using(var file=new FileStream(output,FileMode.CreateNew,FileAccess.Write,FileShare.None,1024*1024,FileOptions.SequentialScan))using(var hash=SHA256.Create()){
                    long written=0;var buf=new byte[1024*1024];int n;
                    while((n=input.Read(buf,0,buf.Length))!=0){cancel.ThrowIfCancellationRequested();if(written+n>row.Size)throw new InvalidDataException("Archive entry exceeded its pinned size.");file.Write(buf,0,n);hash.TransformBlock(buf,0,n,buf,0);written+=n;total+=n;}
                    hash.TransformFinalBlock(new byte[0],0,0);file.Flush(true);
                    if(written!=row.Size||Hex(hash.Hash)!=row.Sha)throw new InvalidDataException("Archive entry failed SHA-256.");
                }
                Ordinary(output,false);count++;
                if(progress!=null&&(count%8==0||count==rows.Count))progress((int)(100L*total/s.UnpackedBytes),count.ToString(CultureInfo.InvariantCulture)+" / "+rows.Count.ToString(CultureInfo.InvariantCulture));
            }
        }
        if(seen.Count!=rows.Count||total!=s.UnpackedBytes)throw new InvalidDataException("Incomplete embedded archive.");
        cancel.ThrowIfCancellationRequested();
        string marker=Under(stage,Marker);using(var f=new FileStream(marker,FileMode.CreateNew,FileAccess.Write,FileShare.None)){byte[] text=new UTF8Encoding(false).GetBytes(MarkerText(s));f.Write(text,0,text.Length);f.Flush(true);}
    }
    // Cleanup is restricted to this process's unique sibling stage, never an installed version or profile.
    static void CleanOwnedStage(string root,string stage){
        if(!String.Equals(Path.GetDirectoryName(stage),root,StringComparison.OrdinalIgnoreCase)||!Regex.IsMatch(Path.GetFileName(stage),@"^\.install-[a-f0-9]{32}$"))return;
        if(!Exists(stage))return;Clean(stage,stage);
    }
    static void Clean(string root,string directory){
        if(directory!=root&&!directory.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("Stage cleanup refused.");
        Ordinary(directory,true);
        foreach(string path in Directory.EnumerateFileSystemEntries(directory)){
            FileAttributes attr=File.GetAttributes(path);if((attr&(FileAttributes.ReparsePoint|FileAttributes.Device))!=0)throw new InvalidOperationException("Redirected stage cleanup refused.");
            if((attr&FileAttributes.Directory)!=0)Clean(root,path);else{Ordinary(path,false);File.Delete(path);}
        }
        Ordinary(directory,true);Directory.Delete(directory,false);
    }
    internal static Result Install(string localAppData,Stream archive,Stream manifest,Spec s,CancellationToken cancel,Action<int,string> progress){
        ValidateSpec(s);cancel.ThrowIfCancellationRequested();
        if(String.IsNullOrWhiteSpace(localAppData)||!Path.IsPathRooted(localAppData)||localAppData.StartsWith(@"\\",StringComparison.Ordinal))throw new InvalidOperationException("Install requires a local user directory.");
        string local=Path.GetFullPath(localAppData).TrimEnd(Path.DirectorySeparatorChar);if(new DriveInfo(Path.GetPathRoot(local)).DriveType!=DriveType.Fixed)throw new InvalidOperationException("Install requires a local fixed drive.");
        DirectoryChain(local,false);
        string root=Path.Combine(local,"Programs","JARVIS Nexus Public");DirectoryChain(root,true);
        string target=Under(root,s.Version),lockPath=Under(root,".setup.lock");
        if(Exists(lockPath))Ordinary(lockPath,false);
        using(var own=new FileStream(lockPath,FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)){
            var rows=Manifest(manifest,s,cancel);string launcher=Under(target,s.Launcher);
            if(Exists(target)){CheckExisting(target,rows,s,cancel,progress);return new Result{Directory=target,Launcher=launcher,Existing=true};}
            if(new DriveInfo(Path.GetPathRoot(root)).AvailableFreeSpace<s.UnpackedBytes+256L*1024*1024)throw new IOException("Not enough disk space to install JARVIS.");
            string stage=Path.Combine(root,".install-"+Guid.NewGuid().ToString("N"));
            if(Exists(stage))throw new IOException("Installer stage collision.");
            Directory.CreateDirectory(stage);Ordinary(stage,true);
            try{
                Extract(archive,stage,rows,s,cancel,progress);cancel.ThrowIfCancellationRequested();DirectoryChain(root,false);
                if(Exists(target))throw new IOException("Install target appeared; existing directory was not overwritten.");
                Directory.Move(stage,target);Ordinary(target,true);Ordinary(launcher,false);
                return new Result{Directory=target,Launcher=launcher,Existing=false};
            }finally{try{CleanOwnedStage(root,stage);}catch{/* fail closed: leave only this abandoned isolated stage for manual review */}}
        }
    }
    internal static string CreateShortcut(string desktop,string launcher,string working,ShortcutBackend backend){
        desktop=Path.GetFullPath(desktop).TrimEnd(Path.DirectorySeparatorChar);DirectoryChain(desktop,false);Ordinary(launcher,false);DirectoryChain(working,false);
        foreach(string name in new[]{"JARVIS Nexus.lnk","JARVIS Nexus Public.lnk","JARVIS Nexus Public 0.1.14.11.lnk"}){
            string dest=Under(desktop,name);
            if(Exists(dest)){
                try{Ordinary(dest,false);if(backend.Matches(dest,launcher,working,LauncherArgs))return dest;}catch{}
                continue; // never overwrite any pre-existing unrelated link or path
            }
            string temp=Under(desktop,".jarvis-public-"+Guid.NewGuid().ToString("N")+".lnk");
            try{
                if(Exists(temp))throw new IOException("Shortcut temp collision.");backend.Write(temp,launcher,working,LauncherArgs);Ordinary(temp,false);
                if(!backend.Matches(temp,launcher,working,LauncherArgs))throw new InvalidOperationException("Shortcut did not verify.");
                if(Exists(dest))continue;
                File.Move(temp,dest);Ordinary(dest,false);return dest;
            }finally{if(Exists(temp)){try{Ordinary(temp,false);File.Delete(temp);}catch{}}}
        }
        throw new IOException("Desktop shortcut names are already used by other files; existing files were not changed.");
    }
    internal sealed class WshBackend:ShortcutBackend {
        object Shell(){Type type=Type.GetTypeFromProgID("WScript.Shell",true);return Activator.CreateInstance(type);}
        static object Call(object o,string name,BindingFlags flags,object[] args){return o.GetType().InvokeMember(name,flags,null,o,args);}
        static string Get(object o,string name){return Convert.ToString(Call(o,name,BindingFlags.GetProperty,null),CultureInfo.InvariantCulture);}
        static void Set(object o,string name,string value){Call(o,name,BindingFlags.SetProperty,new object[]{value});}
        static void Release(object o){if(o!=null&&Marshal.IsComObject(o))Marshal.FinalReleaseComObject(o);}
        public bool Matches(string shortcut,string target,string working,string args){
            object shell=null,link=null;try{shell=Shell();link=Call(shell,"CreateShortcut",BindingFlags.InvokeMethod,new object[]{shortcut});
                return String.Equals(Get(link,"TargetPath"),target,StringComparison.OrdinalIgnoreCase)&&String.Equals(Get(link,"WorkingDirectory"),working,StringComparison.OrdinalIgnoreCase)&&Get(link,"Arguments")==args;
            }finally{Release(link);Release(shell);}
        }
        public void Write(string shortcut,string target,string working,string args){
            object shell=null,link=null;try{shell=Shell();link=Call(shell,"CreateShortcut",BindingFlags.InvokeMethod,new object[]{shortcut});Set(link,"TargetPath",target);Set(link,"WorkingDirectory",working);Set(link,"Arguments",args);Set(link,"IconLocation",target+",0");Set(link,"Description","JARVIS Nexus Public");Call(link,"Save",BindingFlags.InvokeMethod,null);}
            finally{Release(link);Release(shell);}
        }
    }
    internal static bool AlreadyRunning(Result result){
        foreach(string path in new[]{result.Launcher,Path.Combine(result.Directory,"python-runtime-3.12-x64","pythonw.exe"),Path.Combine(result.Directory,"python-runtime-3.12-x64","python.exe")}){
            foreach(Process p in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(path)))using(p){
                try{if(String.Equals(p.MainModule.FileName,path,StringComparison.OrdinalIgnoreCase))return true;}catch(System.ComponentModel.Win32Exception){}catch(InvalidOperationException){}
            }
        }
        return false;
    }
}

internal sealed class InstallForm:Form {
    readonly Label stage=new Label(),detail=new Label();readonly ProgressBar progress=new ProgressBar();readonly Button cancel=new Button();
    readonly CancellationTokenSource stop=new CancellationTokenSource();bool running;
    internal InstallForm(){
        Text="JARVIS Nexus Public - \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430";Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition=FormStartPosition.CenterScreen;FormBorderStyle=FormBorderStyle.FixedDialog;MaximizeBox=false;MinimizeBox=false;ClientSize=new Size(510,236);
        BackColor=Color.FromArgb(17,20,29);ForeColor=Color.White;Font=new Font("Segoe UI",10f);
        var title=new Label{Text="JARVIS Nexus",Font=new Font("Segoe UI",22f,FontStyle.Bold),ForeColor=Color.LightSkyBlue,AutoSize=false};title.SetBounds(30,20,450,45);
        stage.Text="\u041f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u043a\u0430 \u043a \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0435";stage.SetBounds(30,78,450,28);
        progress.SetBounds(30,113,450,12);progress.Style=ProgressBarStyle.Continuous;
        detail.Text="\u041f\u0440\u043e\u0432\u0435\u0440\u044f\u0435\u043c \u043f\u0443\u0431\u043b\u0438\u0447\u043d\u044b\u0439 \u043f\u0430\u043a\u0435\u0442";detail.SetBounds(30,137,450,45);detail.ForeColor=Color.LightSteelBlue;
        cancel.Text="\u041e\u0442\u043c\u0435\u043d\u0430";cancel.SetBounds(350,188,130,32);cancel.FlatStyle=FlatStyle.Flat;cancel.Click+=delegate{RequestCancel();};
        Controls.AddRange(new Control[]{title,stage,progress,detail,cancel});FormClosing+=delegate(object sender,FormClosingEventArgs e){if(running){e.Cancel=true;RequestCancel();}};
        Shown+=async delegate{
            running=true;
            try{
                PublicInstall.Result result=await Task.Run((Func<PublicInstall.Result>)Install);
                if(stop.IsCancellationRequested){MessageBox.Show(this,"\u0423\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u0430. \u0415\u0441\u043b\u0438 \u0444\u0430\u0439\u043b\u044b \u0443\u0436\u0435 \u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u044b, \u044f\u0440\u043b\u044b\u043a \u0438 \u0437\u0430\u043f\u0443\u0441\u043a \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u044b.",Text);return;}
                progress.Value=100;stage.Text="\u0423\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430 \u0433\u043e\u0442\u043e\u0432\u0430";detail.Text="\u0421\u043e\u0437\u0434\u0430\u0451\u043c \u044f\u0440\u043b\u044b\u043a \u0438 \u043e\u0442\u043a\u0440\u044b\u0432\u0430\u0435\u043c JARVIS";
                try{PublicInstall.CreateShortcut(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),result.Launcher,result.Directory,new PublicInstall.WshBackend());}
                catch(Exception){MessageBox.Show(this,"\u041f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0435 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u043e, \u043d\u043e \u044f\u0440\u043b\u044b\u043a \u043d\u0435 \u0441\u043e\u0437\u0434\u0430\u043d. \u041d\u0430\u0439\u0434\u0438\u0442\u0435 EXE \u0432 \u043f\u0430\u043f\u043a\u0435:\n"+result.Directory,Text,MessageBoxButtons.OK,MessageBoxIcon.Warning);}
                if(!PublicInstall.AlreadyRunning(result))Process.Start(new ProcessStartInfo(result.Launcher,PublicInstall.LauncherArgs){WorkingDirectory=result.Directory,UseShellExecute=false});
            }catch(OperationCanceledException){MessageBox.Show(this,"\u0423\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u0430.",Text);}
            catch(Exception ex){MessageBox.Show(this,"\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u0432\u0435\u0440\u0448\u0438\u0442\u044c \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0443. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0438\u0441\u0430\u043d\u043e.\n"+ex.GetType().Name+": "+ex.Message,Text,MessageBoxButtons.OK,MessageBoxIcon.Error);}
            finally{running=false;Close();}
        };
    }
    void RequestCancel(){stop.Cancel();cancel.Enabled=false;stage.Text="\u041e\u0442\u043c\u0435\u043d\u044f\u0435\u043c \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0443...";}
    PublicInstall.Result Install(){
        var asm=Assembly.GetExecutingAssembly();
        var spec=new PublicInstall.Spec{Version=SetupPins.Version,ArchiveSha=SetupPins.ArchiveSha,ManifestSha=SetupPins.ManifestSha,Launcher=SetupPins.Launcher,ArchiveBytes=SetupPins.ArchiveBytes,UnpackedBytes=SetupPins.UnpackedBytes,Entries=SetupPins.Entries};
        using(var archive=asm.GetManifestResourceStream("public.zip"))using(var manifest=asm.GetManifestResourceStream("public.tsv")){
            if(archive==null||manifest==null)throw new InvalidDataException("Incomplete setup executable.");
            return PublicInstall.Install(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),archive,manifest,spec,stop.Token,(percent,status)=>{
                if(IsDisposed)return;BeginInvoke((Action)delegate{if(stop.IsCancellationRequested)return;stage.Text="\u0423\u0441\u0442\u0430\u043d\u0430\u0432\u043b\u0438\u0432\u0430\u0435\u043c \u043f\u0443\u0431\u043b\u0438\u0447\u043d\u0443\u044e \u0432\u0435\u0440\u0441\u0438\u044e";progress.Value=Math.Max(0,Math.Min(100,percent));detail.Text=status;});
            });
        }
    }
    [STAThread] static void Main(){Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new InstallForm());}
}
