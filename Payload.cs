using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// Draft for the existing .NET Framework launcher. Assumes a trusted local
// per-user root and cooperating writers. This is not a signature verifier.
internal static class Payload {
    const string Marker = ".payload-ready";
    static readonly Encoding Utf8 = new UTF8Encoding(false,true);
    static readonly StringComparer Names = StringComparer.OrdinalIgnoreCase;
    sealed class Row {
        internal string Name, Hash;
        internal long Size;
        internal bool Warm;
    }

    // Serializes extraction, deployment and dependency setup across all builds.
    // A sharing violation is terminal for this attempt. No deletion or PID logic.
    internal static FileStream Enter(string root) {
        CheckDirectory(root);
        try {
            return new FileStream(Path.Combine(root,".launcher-preflight.lock"),
                FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        } catch(IOException ex) {
            if((ex.HResult & 65535)!=32)throw;
            throw new IOException("Подготовка JARVIS уже выполняется. Повторите запуск позже.",ex);
        }
    }

    static void CheckDirectory(string path) {
        var flags=File.GetAttributes(path);
        if((flags&(FileAttributes.Directory|FileAttributes.ReparsePoint))!=FileAttributes.Directory)
            throw new IOException("Unsafe payload directory");
    }
    const int MaxRows=8192, MaxDirs=2048, MaxDepth=24, MaxReady=16;
    static readonly Regex ReadyFile=new Regex(@"\Aready-[0-9a-f]{32}(?:\.tmp)?\z",RegexOptions.CultureInvariant);
    static bool Reserved(string name) {
        foreach(string part in name.Split('/')){
            if(Names.Equals(part,Marker) || Names.Equals(part,"__pycache__") ||
               part.EndsWith(".pyc",StringComparison.OrdinalIgnoreCase) ||
               part.EndsWith(".pyo",StringComparison.OrdinalIgnoreCase) ||
               ReadyFile.IsMatch(part.ToLowerInvariant()))return true;
        }
        return false;
    }

    // Never enumerate or consume a previous run's bytecode. Normal imports
    // do not write to the fresh nonce prefix; an explicit compiler/installer
    // may create it, but no later launcher child reuses it.
    internal static void ConfigurePython(System.Diagnostics.ProcessStartInfo si,string root,Guid release) {
        string parent=Path.GetFullPath(root);
        CheckDirectory(parent);
        foreach(string part in new[]{"python-cache",release.ToString("N")}){
            parent=Path.Combine(parent,part);
            Directory.CreateDirectory(parent);
            CheckDirectory(parent);
        }
        string prefix=Path.Combine(parent,Guid.NewGuid().ToString("N"));
        try {
            File.GetAttributes(prefix);
            throw new IOException("Cache prefix already exists");
        } catch(FileNotFoundException) {}
        si.EnvironmentVariables["PYTHONPYCACHEPREFIX"]=prefix;
        si.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"]="1";
    }

    // Iterative, expected-directories-only walk. Never descend into an
    // unlisted or redirected directory. Fail on unexplained entries.
    static bool Layout(string dir,List<Row> rows,bool cold){
        var files=new HashSet<string>(Names);
        var folders=new HashSet<string>(Names);
        foreach(var row in rows){
            if(!files.Add(row.Name))return false;
            for(int i=row.Name.IndexOf('/');i>=0;i=row.Name.IndexOf('/',i+1)){
                folders.Add(row.Name.Substring(0,i));
                if(folders.Count>MaxDirs)return false;
            }
        }
        if(!cold)files.Add(Marker);
        int left=files.Count+folders.Count+(cold?0:MaxReady);
        int transient=0;
        var todo=new Stack<string>();
        todo.Push("");
        while(todo.Count!=0){
            string relative=todo.Pop();
            string current=relative.Length==0?dir:FilePath(dir,relative);
            CheckDirectory(current);
            foreach(string entry in Directory.EnumerateFileSystemEntries(current)){
                if(--left<0)return false;
                string leaf=Path.GetFileName(entry);
                string name=relative.Length==0?leaf:relative+"/"+leaf;
                var attr=File.GetAttributes(entry);
                if((attr&(FileAttributes.ReparsePoint|FileAttributes.Device))!=0)return false;
                if((attr&FileAttributes.Directory)!=0){
                    if(!folders.Remove(name))return false;
                    todo.Push(name);
                }else if(!files.Remove(name)){
                    if(cold || relative.Length!=0 || !ReadyFile.IsMatch(leaf)
                        || ++transient>MaxReady || new FileInfo(entry).Length>64)return false;
                }
            }
        }
        return files.Count==0 && folders.Count==0;
    }

    static void NameCheck(string name) {
        if(name.Length>1024 || name.Split('/').Length>MaxDepth || Reserved(name))throw new InvalidDataException("Reserved payload name");
        foreach(string s in name.Split('/')){
            if(s.Length==0 || s.EndsWith(" ",StringComparison.Ordinal) || s.EndsWith(".",StringComparison.Ordinal)
                || s.IndexOfAny(Path.GetInvalidFileNameChars())>=0
                || Regex.IsMatch(s,@"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)",RegexOptions.IgnoreCase|RegexOptions.CultureInvariant))
                throw new InvalidDataException("Unsafe payload name");
        }
    }
    static List<Row> Rows(Assembly asm) {
        var rows=new List<Row>();
        var seen=new HashSet<string>(Names);
        using(var stream=asm.GetManifestResourceStream("inventory"))
        using(var reader=new StreamReader(stream,Utf8,false)){
            string line;
            while((line=reader.ReadLine())!=null){
                if(rows.Count>=MaxRows)throw new InvalidDataException("Too many payload rows");
                var p=line.Split('\t');
                long n;
                if(p.Length!=3 || !long.TryParse(p[0],NumberStyles.None,CultureInfo.InvariantCulture,out n)
                    || !Regex.IsMatch(p[1],@"\A[0-9a-f]{64}\z") || !seen.Add(p[2]))
                    throw new InvalidDataException("Bad payload inventory");
                NameCheck(p[2]);
                rows.Add(new Row{Name=p[2],Hash=p[1],Size=n});
            }
        }
        foreach(string required in new[]{"BrowserAccess.exe","jarvis/qt_ambient_dashboard.py","jarvis/qt_ambient_sheen.py","jarvis/qt_minimal_core.py","jarvis/qt_mini_mode.py","jarvis/chat_client.py","jarvis/reminder_command.py","jarvis/chat_recent.py","jarvis/qt_seasonal_snow.py","jarvis/qt_history_sidebar.py","jarvis/qt_sidebar_profile.py","jarvis/privacy_metadata.py","jarvis/qt_icons.py","jarvis/qt_glass_interaction.py","jarvis/app_lifecycle.py","jarvis/qt_runtime.py","jarvis/qt_workflow_history.py","jarvis/qt_workflow_params.py","jarvis/profile_owner.py","main.py","config.json","requirements.txt","jarvis/__init__.py","jarvis/paths.py","jarvis/listener.py","JARVIS_VERSION.txt"})
            if(!seen.Contains(required))throw new InvalidDataException("Incomplete inventory");
        SelectWarmRows(rows);
        return rows;
    }
    static void SelectWarmRows(List<Row> rows) {
        // All non-media files must be warm-hashed. Current source fits the
        // budget; a future larger executable payload needs an explicit budget
        // review rather than silently falling back to timestamps for code.
        long budget=8L*1024*1024;
        foreach(var row in rows){
            if(!WarmHash(row))continue;
            if(row.Size>budget)throw new InvalidDataException("Warm code integrity budget exceeded");
            budget-=row.Size;
            row.Warm=true;
        }
    }
    static string FilePath(string dir,string relative) {
        string prefix=Path.GetFullPath(dir)+Path.DirectorySeparatorChar;
        string f=Path.GetFullPath(Path.Combine(prefix,relative.Replace('/','\\')));
        if(!f.StartsWith(prefix,StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("Payload escaped staging");
        return f;
    }
    static string Hash(string file) {
        using(var sha=SHA256.Create())
        using(var input=File.OpenRead(file))
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
    }
    // Cold verification covers everything. Only current non-executed
    // bundled media may use size/timestamp checks on a warm launch.
    // New/unknown extensions default to content hashes.
    static bool WarmHash(Row row) {
        switch(Path.GetExtension(row.Name).ToLowerInvariant()){
            case ".wav":case ".png":case ".jpg":case ".jpeg":case ".ico":return false;
            default:return true;
        }
    }
    static bool Verify(string dir,List<Row> rows,string id,bool cold) {
        CheckDirectory(dir);
        if(!Layout(dir,rows,cold))return false;
        var stamp=new StringBuilder(id).Append('\n');
        foreach(var row in rows){
            string file=FilePath(dir,row.Name);
            var info=new FileInfo(file);
            if(!info.Exists || (info.Attributes&FileAttributes.ReparsePoint)!=0 || info.Length!=row.Size)return false;
            if((cold || row.Warm) && !String.Equals(Hash(file),row.Hash,StringComparison.Ordinal))return false;
            stamp.Append(info.LastWriteTimeUtc.Ticks.ToString(CultureInfo.InvariantCulture)).Append('\n');
        }
        string marker=Path.Combine(dir,Marker);
        if(!cold){
            var info=new FileInfo(marker);
            return info.Exists && (info.Attributes&FileAttributes.ReparsePoint)==0 &&
                info.Length==stamp.Length && File.ReadAllText(marker,Utf8)==stamp.ToString();
        }
        byte[] bytes=Utf8.GetBytes(stamp.ToString());
        using(var output=new FileStream(marker,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
            output.Write(bytes,0,bytes.Length);
            output.Flush(true);
        }
        return true;
    }
    static bool Reusable(string dir,List<Row> rows,string id) {
        try {return Verify(dir,rows,id,false);}
        catch(FileNotFoundException){return false;}
        catch(DirectoryNotFoundException){return false;}
        catch(DecoderFallbackException){return false;}
    }
    internal static string Ensure(Assembly asm,string requested,Action<int,string,string> report) {
        var rows=Rows(asm);
        string id=asm.ManifestModule.ModuleVersionId.ToString("N");
        var versions=Path.GetDirectoryName(requested);
        Directory.CreateDirectory(versions);
        CheckDirectory(versions);
        // Never overwrite or rename a tree another release might still use.
        for(int attempt=0;attempt<8;attempt++){
            string dir=attempt==0?requested:requested+".r"+attempt.ToString(CultureInfo.InvariantCulture);
            if(Directory.Exists(dir)){
                if(Reusable(dir,rows,id))return dir;
                continue;
            }
            string tmp=Path.Combine(versions,".stage-"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tmp);
            CheckDirectory(tmp);
            using(var zip=new ZipArchive(asm.GetManifestResourceStream("app"),ZipArchiveMode.Read)){
                if(zip.Entries.Count!=rows.Count)throw new InvalidDataException("Inventory count mismatch");
                for(int i=0;i<rows.Count;i++){
                    var entry=zip.Entries[i];
                    var row=rows[i];
                    if(entry.FullName!=row.Name || entry.Length!=row.Size)
                        throw new InvalidDataException("Inventory entry mismatch");
                    string file=FilePath(tmp,row.Name);
                    string folder=tmp;
                    var components=row.Name.Split('/');
                    for(int j=0;j<components.Length-1;j++){
                        folder=Path.Combine(folder,components[j]);
                        Directory.CreateDirectory(folder);
                        CheckDirectory(folder);
                    }
                    using(var input=entry.Open())
                    using(var output=new FileStream(file,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                        input.CopyTo(output);
                    if(i%8==0)report(5+40*i/rows.Count,"Распаковка компонентов",(i+1)+" из "+rows.Count);
                }
            }
            if(!Verify(tmp,rows,id,true))throw new InvalidDataException("Staged payload verification failed");
            try {Directory.Move(tmp,dir);}
            catch(IOException){
                // Nonparticipating publisher: accept only a verified winner.
                if(!Directory.Exists(dir))throw;
            }
            if(Reusable(dir,rows,id))return dir;
            throw new InvalidDataException("Published payload verification failed");
        }
        throw new IOException("Нет свободного проверенного каталога JARVIS.");
    }
}
