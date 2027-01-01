using System;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Threading;
using System.Collections.Generic;
using System.Globalization;
using System.Diagnostics;
using System.Text;

// Public-distribution bootstrap only. Existing inference integrity checks remain independent.
// The receipt is a performance hint, not a trust decision: runtime must hash before use.
internal static class PublicModelBootstrap {
    internal sealed class Asset {
        internal readonly string Relative, Url, Sha;
        internal readonly long Size;
        internal Asset(string relative,string url,long size,string sha){Relative=relative;Url=url;Size=size;Sha=sha;}
    }
    internal sealed class Response : IDisposable {
        internal Stream Body;
        internal int Status;
        internal long Length;
        internal string Range;
        internal IDisposable Owner;
        internal CancellationTokenRegistration CancelRegistration;
        public void Dispose(){try{if(Body!=null)Body.Dispose();}finally{try{if(Owner!=null)Owner.Dispose();}finally{CancelRegistration.Dispose();}}}
    }
    internal delegate Response OpenResponse(Uri url,long offset,CancellationToken cancel);
    static readonly string QwenRoot="https://huggingface.co/bartowski/Qwen_Qwen3.5-2B-GGUF/resolve/7d26695454df6de5fbcce2e58681e62dae06ce43/";
    internal const string TinyZipUrl="https://github.com/start-life/tinyasr-cli/releases/download/v1.3.1/tinyasr-cli-windows-x64.zip";
    internal const long TinyZipLimit=3488148L;
    internal const string TinyZipSha="12e82ba03d14adc317b2a5f376e8839ae7ad7fff8d15d7d1ca725aa3a555d46a";
    internal static readonly Asset[] Assets={
        new Asset("models/qwen/Qwen_Qwen3.5-2B-Q4_K_M.gguf",QwenRoot+"Qwen_Qwen3.5-2B-Q4_K_M.gguf",1396198496L,"57a1085840f497d764a7fc5d346922dbde961efb54cc792ea81d694fd846a1d8"),
        new Asset("models/qwen/mmproj-Qwen_Qwen3.5-2B-f16.gguf",QwenRoot+"mmproj-Qwen_Qwen3.5-2B-f16.gguf",668227136L,"044a0ea136cca70711ae16e23b24d754b44eab6f2462d187aee4d7c7a9503d36"),
        new Asset("TinyASR/en-ru-uk.tzf","https://huggingface.co/LifeAi-dev/tinyasr/resolve/ffbebc71d9064b5b8e2c5eacb3e9681737e61f10/en-ru-uk.tzf",38257705L,"78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69"),
        new Asset("TinyASR/tinyasr-cli.exe",TinyZipUrl,4874041L,"3bb6156ab422b2102b0e80a6836f0edc00e458e64c4b94e32e53846d0b90c420")
    };
    static readonly string[] NoticeNames={"COPYING.txt","SILERO_VAD_LICENSE.txt","SOURCE.txt"};
    static readonly long[] NoticeSizes={35823,1095,297};
    static readonly string[] NoticeHashes={"230184f60bae2feaf244f10a8bac053c8ff33a183bcc365b4d8b876d2b7f4809","9cb98d261a9f2dfd347ee43b314343c68fe063ecc7f31514e24b248b1be727c6","713eca65eb44accc86d795c7a02e99fd76dca0ae5b4686b6e8f1c053a546b607"};
    static bool NoticeMatch(string root,int i){
        string path=Target(root,"TinyASR/upstream-notices/"+NoticeNames[i]);
        if(!ExistsOrdinary(path))return false;CheckDirectory(Path.GetDirectoryName(path),false);
        if(new FileInfo(path).Length!=NoticeSizes[i])return false;
        using(var h=SHA256.Create())using(var stream=File.OpenRead(path))return Hex(h.ComputeHash(stream))==NoticeHashes[i];
    }
    const string Cache=".jarvis-public-model-cache-v1.tsv";
    const string Lock=".jarvis-public-model-download.lock";

    static string Hex(byte[] digest){return BitConverter.ToString(digest).Replace("-","").ToLowerInvariant();}
    static string SafeRoot(string root){
        if(String.IsNullOrWhiteSpace(root)||!Path.IsPathRooted(root)||root.StartsWith(@"\\",StringComparison.Ordinal))throw new InvalidOperationException("Model folder must be on a local fixed disk.");
        root=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
        if(new DriveInfo(Path.GetPathRoot(root)).DriveType!=DriveType.Fixed)throw new InvalidOperationException("Extract JARVIS to a local fixed drive.");
        CheckDirectory(root,false);return root;
    }
    static void CheckDirectory(string path,bool create){
        var d=new DirectoryInfo(path);if(d.Parent!=null)CheckDirectory(d.Parent.FullName,false);
        if(!d.Exists){if(!create)throw new DirectoryNotFoundException("Required package folder is missing.");Directory.CreateDirectory(d.FullName);}
        d.Refresh();if(!d.Exists||(d.Attributes&FileAttributes.ReparsePoint)!=0)throw new InvalidOperationException("Redirected model directory refused.");
    }
    static string Target(string root,string relative){
        if(String.IsNullOrEmpty(relative)||relative.IndexOf('\\')>=0||relative.IndexOf(':')>=0||relative.StartsWith("/",StringComparison.Ordinal))throw new InvalidOperationException("Unsafe model name.");
        foreach(string part in relative.Split('/'))if(part==""||part=="."||part==".."||part.EndsWith(".",StringComparison.Ordinal)||part.EndsWith(" ",StringComparison.Ordinal))throw new InvalidOperationException("Unsafe model name.");
        string result=Path.GetFullPath(Path.Combine(root,relative.Replace('/',Path.DirectorySeparatorChar)));
        if(!result.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("Unsafe model path.");
        return result;
    }
    static bool ExistsOrdinary(string path){
        try{var a=File.GetAttributes(path);if((a&(FileAttributes.Directory|FileAttributes.ReparsePoint|FileAttributes.Device))!=0)throw new InvalidOperationException("Redirected or nonordinary model file refused.");return true;}
        catch(FileNotFoundException){return false;}catch(DirectoryNotFoundException){return false;}
    }
    static void EnsureParent(string path){string parent=Path.GetDirectoryName(path);if(!Directory.Exists(parent)){string previous=Path.GetDirectoryName(parent);if(!Directory.Exists(previous))EnsureParent(parent);CheckDirectory(parent,true);}else CheckDirectory(parent,false);}
    static bool MatchFile(string path,Asset asset,CancellationToken cancel,Action<long> progress){
        if(!ExistsOrdinary(path))return false;
        var info=new FileInfo(path);if(info.Length!=asset.Size)return false;
        long total=0;using(var sha=SHA256.Create())using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read,1024*1024,FileOptions.SequentialScan)){
            var buf=new byte[1024*1024];int n;while((n=f.Read(buf,0,buf.Length))!=0){cancel.ThrowIfCancellationRequested();total+=n;sha.TransformBlock(buf,0,n,buf,0);if(progress!=null)progress(total);}
            sha.TransformFinalBlock(new byte[0],0,0);cancel.ThrowIfCancellationRequested();return total==asset.Size&&String.Equals(Hex(sha.Hash),asset.Sha,StringComparison.Ordinal);
        }
    }
    static string Receipt(string root,Asset[] assets){
        var s=new StringBuilder("JARVIS-PUBLIC-MODELS-1\n");
        foreach(var a in assets){
            string path=Target(root,a.Relative);CheckDirectory(Path.GetDirectoryName(path),false);
            if(!ExistsOrdinary(path))return null;var info=new FileInfo(path);
            if(info.Length!=a.Size)return null;
            s.Append(a.Relative).Append('\t').Append(info.Length.ToString(CultureInfo.InvariantCulture)).Append('\t').Append(info.LastWriteTimeUtc.Ticks.ToString(CultureInfo.InvariantCulture)).Append('\t').Append(a.Sha).Append('\n');
        }
        for(int i=0;i<NoticeNames.Length;i++){
            if(!NoticeMatch(root,i))return null;
            s.Append(NoticeNames[i]).Append('\t').Append(NoticeSizes[i].ToString(CultureInfo.InvariantCulture)).Append('\t').Append(NoticeHashes[i]).Append('\n');
        }
        return s.ToString();
    }
    internal static void RequirePackage(string launcherDirectory){
        try{
            string root=SafeRoot(launcherDirectory);
            foreach(string required in new[]{"python-runtime-3.12-x64/python.exe","python-runtime-3.12-x64/pythonw.exe","python-runtime-3.12-x64/python312.dll","models/qwen/llama-runtime/llama-server.exe"}){
                string path=Target(root,required);CheckDirectory(Path.GetDirectoryName(path),false);if(!ExistsOrdinary(path))throw new IOException("Package incomplete.");
            }
        }catch(Exception e){
            if(!(e is IOException||e is UnauthorizedAccessException||e is InvalidOperationException))throw;
            throw new InvalidOperationException("\u0420\u0430\u0441\u043f\u0430\u043a\u0443\u0439\u0442\u0435 \u0432\u0435\u0441\u044c \u0430\u0440\u0445\u0438\u0432 JARVIS \u0432 \u043e\u0431\u044b\u0447\u043d\u0443\u044e \u043f\u0430\u043f\u043a\u0443 \u043d\u0430 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u043e\u043c \u0434\u0438\u0441\u043a\u0435 \u0438 \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0435 EXE \u0438\u0437 \u043d\u0435\u0451. \u041d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439\u0442\u0435 EXE \u043f\u0440\u044f\u043c\u043e \u0438\u0437 ZIP.");
        }
    }
    internal static bool NeedsSetup(string launcherDirectory){
        try{
            string root=SafeRoot(launcherDirectory),receipt=Receipt(root,Assets),cache=Target(root,Cache);
            return receipt==null||!ExistsOrdinary(cache)||new FileInfo(cache).Length>4096||File.ReadAllText(cache,Encoding.UTF8)!=receipt;
        }catch(IOException){return true;}catch(UnauthorizedAccessException){return true;}catch(InvalidOperationException){return true;}
    }
    static void WriteReceipt(string root,Asset[] assets){
        string text=Receipt(root,assets);if(text==null)throw new InvalidOperationException("Model cache changed during finalization.");
        string path=Target(root,Cache),temp=Target(root,Cache+"."+Guid.NewGuid().ToString("N")+".tmp");
        try{
            using(var f=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){byte[] data=new UTF8Encoding(false).GetBytes(text);f.Write(data,0,data.Length);f.Flush(true);}
            if(ExistsOrdinary(path))File.Replace(temp,path,null);else File.Move(temp,path);
        }finally{if(ExistsOrdinary(temp))File.Delete(temp);}
    }
    static bool Allowed(Uri uri,bool github){
        if(uri==null||!uri.IsAbsoluteUri||uri.Scheme!="https"||!uri.IsDefaultPort||uri.UserInfo!=""||uri.Fragment!="")return false;
        string h=uri.IdnHost.ToLowerInvariant();
        return github?(h=="github.com"||h=="release-assets.githubusercontent.com"||h=="objects.githubusercontent.com"||h=="github-releases.githubusercontent.com")
                     :(h=="huggingface.co"||h.EndsWith(".huggingface.co",StringComparison.Ordinal)||h.EndsWith(".hf.co",StringComparison.Ordinal)||h=="hf.co");
    }
    internal static bool AllowedForTest(Uri uri,bool github){return Allowed(uri,github);}
    static Response OpenHttps(Uri url,long offset,CancellationToken cancel){
        bool github=url.IdnHost=="github.com";if(!Allowed(url,github))throw new InvalidOperationException("Unapproved model download origin.");
        ServicePointManager.SecurityProtocol|=SecurityProtocolType.Tls12;
        for(int redirect=0;redirect<=6;redirect++){
            cancel.ThrowIfCancellationRequested();if(!Allowed(url,github))throw new InvalidOperationException("Unapproved model download redirect.");
            var request=(HttpWebRequest)WebRequest.Create(url);request.Method="GET";request.AllowAutoRedirect=false;request.UseDefaultCredentials=false;request.Credentials=null;request.UserAgent="JARVIS-Public-Model-Bootstrap/1";request.Timeout=30000;request.ReadWriteTimeout=30000;request.AutomaticDecompression=DecompressionMethods.None;
            request.Headers[HttpRequestHeader.AcceptEncoding]="identity";if(offset>0)request.AddRange(offset);
            CancellationTokenRegistration reg=cancel.Register(()=>{try{request.Abort();}catch{}});
            HttpWebResponse response=null;
            try{
                response=(HttpWebResponse)request.GetResponse();
                int status=(int)response.StatusCode;
                if(status==301||status==302||status==303||status==307||status==308){
                    string location=response.Headers["Location"];Uri next;if(String.IsNullOrEmpty(location)||!Uri.TryCreate(url,location,out next))throw new InvalidOperationException("Invalid model redirect.");
                    response.Close();response=null;reg.Dispose();url=next;continue;
                }
                var result=new Response{Status=status,Length=response.ContentLength,Range=response.Headers["Content-Range"],Body=response.GetResponseStream(),Owner=response,CancelRegistration=reg};
                response=null;return result;
            }catch(WebException){if(response!=null)response.Close();reg.Dispose();cancel.ThrowIfCancellationRequested();throw new IOException("Model download failed. Check Internet access and retry.");}
            catch{if(response!=null)response.Close();reg.Dispose();throw;}
        }
        throw new InvalidOperationException("Too many model download redirects.");
    }
    static void CheckSpace(string root,long need){
        if(need<0||new DriveInfo(Path.GetPathRoot(root)).AvailableFreeSpace<need+512L*1024*1024)throw new IOException("Not enough disk space. Free at least the remaining model bytes plus 512 MB and retry.");
    }
    static long PartialSize(string p,long size){
        if(!ExistsOrdinary(p))return 0;long n=new FileInfo(p).Length;
        if(n<0||n>size)throw new InvalidOperationException("Invalid partial model file. Remove the .jarvis-download.part file and retry.");return n;
    }
    internal static void EnsureFileForTest(string root,Asset a,OpenResponse open,CancellationToken cancel,Action<long> report){EnsureFile(root,a,open,cancel,(n,v)=>{if(report!=null)report(n);});}
    static void EnsureFile(string root,Asset a,OpenResponse open,CancellationToken cancel,Action<long,bool> report){
        string path=Target(root,a.Relative);EnsureParent(path);string part=path+".jarvis-download.part";
        cancel.ThrowIfCancellationRequested();
        if(ExistsOrdinary(path)){
            if(!MatchFile(path,a,cancel,n=>{if(report!=null)report(n,true);}))throw new InvalidOperationException("Existing model does not match its pinned hash. Rename or remove that exact model file, then retry.");
            return;
        }
        long offset=PartialSize(part,a.Size);CheckSpace(root,a.Size-offset);
        if(offset<a.Size){
            using(var response=open(new Uri(a.Url),offset,cancel)){
                cancel.ThrowIfCancellationRequested();
                if(response.Status==200&&offset>0)offset=0; // server ignored Range, restart only owned partial
                else if(response.Status!=200&&response.Status!=206)throw new IOException("Unexpected model download status.");
                if(response.Status==206&&response.Range!="bytes "+offset.ToString(CultureInfo.InvariantCulture)+"-"+(a.Size-1).ToString(CultureInfo.InvariantCulture)+"/"+a.Size.ToString(CultureInfo.InvariantCulture))throw new IOException("Model resume range did not match the pinned file.");
                if(response.Status==200&&offset!=0||response.Length>=0&&response.Length!=a.Size-offset)throw new IOException("Unexpected model download length.");
                CheckSpace(root,a.Size-offset);ExistsOrdinary(part);
                using(var file=new FileStream(part,offset==0?FileMode.Create:FileMode.Open,FileAccess.Write,FileShare.None,1024*1024,FileOptions.SequentialScan)){
                    if(file.Length!=offset)throw new IOException("Partial model changed during download.");file.Position=offset;
                    var buffer=new byte[1024*1024];int read;while((read=response.Body.Read(buffer,0,buffer.Length))!=0){cancel.ThrowIfCancellationRequested();if(file.Position+read>a.Size)throw new IOException("Model exceeded pinned length.");file.Write(buffer,0,read);if(report!=null)report(file.Position,false);}
                    file.Flush(true);cancel.ThrowIfCancellationRequested();if(file.Length!=a.Size)throw new IOException("Model download incomplete; retry resumes the partial file.");
                }
            }
        }
        if(report!=null)report(a.Size,true);
        if(!MatchFile(part,a,cancel,null)){if(ExistsOrdinary(part))File.Delete(part);throw new InvalidOperationException("Downloaded model hash did not match. The invalid partial file was discarded; retry from the pinned source.");}
        cancel.ThrowIfCancellationRequested();CheckDirectory(Path.GetDirectoryName(path),false);
        if(ExistsOrdinary(path))throw new IOException("Model appeared during download; not overwritten.");
        File.Move(part,path);
    }
    static string HexBytes(byte[] bytes){using(var sha=SHA256.Create())return Hex(sha.ComputeHash(bytes));}
    static bool SafeEntry(string name){
        if(String.IsNullOrEmpty(name)||name.IndexOf('\\')>=0||name.IndexOf(':')>=0||name.StartsWith("/",StringComparison.Ordinal))return false;
        foreach(string part in name.TrimEnd('/').Split('/'))if(part==""||part=="."||part==".."||part.EndsWith(".",StringComparison.Ordinal)||part.EndsWith(" ",StringComparison.Ordinal))return false;
        return true;
    }
    internal static void ExtractEngineForTest(string archive,string target,Asset a,CancellationToken cancel){ExtractEngine(archive,target,a,cancel);}
    static void ExtractEngine(string archive,string target,Asset a,CancellationToken cancel){
        string part=target+".jarvis-download.part";if(ExistsOrdinary(part))File.Delete(part);
        try{
            var notices=new Dictionary<string,byte[]>(StringComparer.OrdinalIgnoreCase);
            using(var zip=ZipFile.OpenRead(archive)){
                if(zip.Entries.Count>256)throw new InvalidDataException("Unexpected TinyASR archive size.");
                ZipArchiveEntry exe=null;var names=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach(var entry in zip.Entries){
                    if(!SafeEntry(entry.FullName)||!names.Add(entry.FullName))throw new InvalidDataException("Unsafe TinyASR archive entry.");
                    if(String.Equals(entry.Name,"tinyasr-cli.exe",StringComparison.OrdinalIgnoreCase)){if(exe!=null||entry.Length!=a.Size)throw new InvalidDataException("Unexpected TinyASR executable entry.");exe=entry;}
                    foreach(string known in NoticeNames)if(String.Equals(entry.Name,known,StringComparison.OrdinalIgnoreCase)){
                        if(notices.ContainsKey(known)||entry.Length<1||entry.Length>128*1024)throw new InvalidDataException("Unexpected TinyASR notice entry.");
                        using(var input=entry.Open())using(var output=new MemoryStream()){
                            var block=new byte[4096];int n;while((n=input.Read(block,0,block.Length))!=0){cancel.ThrowIfCancellationRequested();if(output.Length+n>128*1024)throw new InvalidDataException("Oversized TinyASR notice.");output.Write(block,0,n);}
                            byte[] bytes=output.ToArray();string text=new UTF8Encoding(false,true).GetString(bytes);
                            foreach(char c in text)if(Char.IsControl(c)&&c!='\r'&&c!='\n'&&c!='\t')throw new InvalidDataException("Nontext TinyASR notice.");
                            if(known=="SOURCE.txt"&&text.IndexOf("05b15c7",StringComparison.OrdinalIgnoreCase)<0)throw new InvalidDataException("TinyASR release source notice did not match the pinned commit.");
                            notices[known]=bytes;
                        }
                    }
                }
                if(exe==null||notices.Count!=NoticeNames.Length)throw new InvalidDataException("TinyASR archive lacks pinned executable or required upstream notices.");
                using(var input=exe.Open())using(var output=new FileStream(part,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                    var buf=new byte[1024*1024];int n;while((n=input.Read(buf,0,buf.Length))!=0){cancel.ThrowIfCancellationRequested();if(output.Position+n>a.Size)throw new InvalidDataException("TinyASR executable exceeded pinned length.");output.Write(buf,0,n);}output.Flush(true);
                }
            }
            if(!MatchFile(part,a,cancel,null))throw new InvalidDataException("TinyASR executable hash did not match.");
            cancel.ThrowIfCancellationRequested();
            string noticeDir=Path.Combine(Path.GetDirectoryName(target),"upstream-notices");
            CheckDirectory(noticeDir,true);
            foreach(var n in notices){
                cancel.ThrowIfCancellationRequested();string dest=Path.Combine(noticeDir,n.Key);
                if(ExistsOrdinary(dest)){
                    if(new FileInfo(dest).Length!=n.Value.Length)throw new IOException("Existing TinyASR notice differs; not overwritten.");
                    byte[] existing=File.ReadAllBytes(dest);if(existing.Length!=n.Value.Length||HexBytes(existing)!=HexBytes(n.Value))throw new IOException("Existing TinyASR notice differs; not overwritten.");
                }else{
                    string temp=dest+"."+Guid.NewGuid().ToString("N")+".tmp";
                    try{using(var f=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){f.Write(n.Value,0,n.Value.Length);f.Flush(true);}File.Move(temp,dest);}
                    finally{if(ExistsOrdinary(temp))File.Delete(temp);}
                }
            }
            cancel.ThrowIfCancellationRequested();
            if(ExistsOrdinary(target)){if(!MatchFile(target,a,cancel,null))throw new IOException("TinyASR executable appeared during download; not overwritten.");}
            else File.Move(part,target);
        }finally{if(ExistsOrdinary(part))File.Delete(part);}
    }
    internal static void VerifyArchiveForTest(string archive,long size,string sha,CancellationToken cancel){VerifyArchive(archive,size,sha,cancel);}
    static void VerifyArchive(string archive,long size,string sha,CancellationToken cancel){
        if(!MatchFile(archive,new Asset("archive",TinyZipUrl,size,sha),cancel,null))throw new InvalidDataException("TinyASR release archive hash did not match the pinned official asset.");
    }
    static void EnsureEngine(string root,Asset a,OpenResponse open,CancellationToken cancel,Action<long,bool> report){
        string target=Target(root,a.Relative);EnsureParent(target);
        if(ExistsOrdinary(target)){
            if(!MatchFile(target,a,cancel,n=>{if(report!=null)report(n,true);}))throw new InvalidOperationException("Existing TinyASR executable failed verification. Rename or remove it, then retry.");
            bool allNotices=true;
            for(int i=0;i<NoticeNames.Length;i++)if(!NoticeMatch(root,i)){allNotices=false;break;}
            if(allNotices)return;
        }
        string archive=Target(root,"TinyASR/.tinyasr-cli-v1.3.1-download.zip");CheckSpace(root,TinyZipLimit+a.Size);
        try{
            if(ExistsOrdinary(archive))File.Delete(archive);
            using(var response=open(new Uri(a.Url),0,cancel)){
                if(response.Status!=200||response.Length>=0&&response.Length!=TinyZipLimit)throw new IOException("Unexpected TinyASR archive response.");
                using(var output=new FileStream(archive,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                    var buf=new byte[1024*1024];int n;while((n=response.Body.Read(buf,0,buf.Length))!=0){cancel.ThrowIfCancellationRequested();if(output.Position+n>TinyZipLimit)throw new IOException("TinyASR archive exceeds its permitted size.");output.Write(buf,0,n);if(report!=null)report(Math.Min(a.Size,output.Position),false);}output.Flush(true);
                    if(output.Length!=TinyZipLimit)throw new IOException("Incomplete TinyASR archive.");
                }
            }
            if(report!=null)report(a.Size,true);
            VerifyArchive(archive,TinyZipLimit,TinyZipSha,cancel);
            ExtractEngine(archive,target,a,cancel);
            for(int i=0;i<NoticeNames.Length;i++)if(!NoticeMatch(root,i))throw new InvalidDataException("Pinned TinyASR notice verification failed.");
        }finally{if(ExistsOrdinary(archive))File.Delete(archive);}
    }
    internal static string LocalCacheRoot(){
        string local=Environment.GetEnvironmentVariable("LOCALAPPDATA");
        return String.IsNullOrWhiteSpace(local)?Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData):local;
    }
    internal static void Ensure(string launcherDirectory,IProgress<BootstrapProgress> progress,CancellationToken cancel){
        EnsureCore(launcherDirectory,Assets,LocalCacheRoot(),OpenHttps,progress,cancel);
    }
    // Test fixture uses the same lock, reuse, verification, fallback, and receipt entry point with small pinned model data.
    internal static void EnsureCore(string launcherDirectory,Asset[] assets,string localAppData,OpenResponse open,IProgress<BootstrapProgress> progress,CancellationToken cancel){
        string root=SafeRoot(launcherDirectory),lockPath=Target(root,Lock);ExistsOrdinary(lockPath);
        using(var own=new FileStream(lockPath,FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None)){
            // First-run only: discover prior app-owned versions, never scan elsewhere.
            // Verify each absent component before considering any network transfer.
            var prior=PublicCacheReuse.Roots(root,localAppData);
            if(prior.Count>0){
                long expected=0,baseBytes=0;foreach(var item in assets)expected+=item.Size;
                for(int i=0;i<assets.Length;i++){
                    cancel.ThrowIfCancellationRequested();var item=assets[i];string target=Target(root,item.Relative);int ordinal=i+1;long start=baseBytes;EnsureParent(target);var reuseWatch=Stopwatch.StartNew();long last=-500;
                    if(!ExistsOrdinary(target))PublicCacheReuse.TryReuse(prior,root,item.Relative,item.Size,item.Sha,cancel,n=>{
                        if(progress==null||(reuseWatch.ElapsedMilliseconds-last<250&&n<item.Size))return;last=reuseWatch.ElapsedMilliseconds;
                        progress.Report(new BootstrapProgress{Filename=Path.GetFileName(item.Relative),FileIndex=ordinal,FileCount=assets.Length,FileBytes=n,FileTotal=item.Size,TotalBytes=start+n,TotalExpected=expected,Status="Проверка SHA-256"});
                    });
                    baseBytes+=item.Size;
                }
                for(int i=0;i<NoticeNames.Length;i++){
                    cancel.ThrowIfCancellationRequested();string relative="TinyASR/upstream-notices/"+NoticeNames[i];string path=Target(root,relative);EnsureParent(path);
                    if(!ExistsOrdinary(path))PublicCacheReuse.TryReuse(prior,root,relative,NoticeSizes[i],NoticeHashes[i],cancel,null);
                }
            }
            long requiredSpace=0;
            foreach(var asset in assets){
                string target=Target(root,asset.Relative);bool present=ExistsOrdinary(target);
                if(asset.Relative.EndsWith("/tinyasr-cli.exe",StringComparison.Ordinal)){
                    bool allNotices=true;
                    for(int i=0;i<NoticeNames.Length;i++)if(!NoticeMatch(root,i)){allNotices=false;break;}
                    if(!present||!allNotices)requiredSpace+=TinyZipLimit+asset.Size;
                }else if(!present)requiredSpace+=asset.Size-PartialSize(target+".jarvis-download.part",asset.Size);
            }
            CheckSpace(root,requiredSpace);
            long total=0,done=0;foreach(var a in assets)total+=a.Size;
            for(int index=0;index<assets.Length;index++){
                cancel.ThrowIfCancellationRequested();var a=assets[index];string name=Path.GetFileName(a.Relative);int ordinal=index+1;long start=done,lastBytes=-1;
                var watch=Stopwatch.StartNew();long lastNotify=-500;bool previousVerification=false;
                Action<long,bool> report=(bytes,verification)=>{if(progress==null)return;long ms=watch.ElapsedMilliseconds;if(ms-lastNotify<250&&bytes<a.Size&&verification==previousVerification)return;
                    double speed=!verification&&!previousVerification&&lastBytes>=0&&ms>lastNotify&&bytes>=lastBytes?(bytes-lastBytes)*1000.0/(ms-lastNotify):0;
                    lastNotify=ms;lastBytes=bytes;previousVerification=verification;
                    progress.Report(new BootstrapProgress{Filename=name,FileIndex=ordinal,FileCount=assets.Length,FileBytes=Math.Min(a.Size,bytes),FileTotal=a.Size,TotalBytes=start+Math.Min(a.Size,bytes),TotalExpected=total,BytesPerSecond=speed,Status=verification?"\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 SHA-256":""});};
                report(0,false);if(a.Relative.EndsWith("/tinyasr-cli.exe",StringComparison.Ordinal))EnsureEngine(root,a,open,cancel,report);else EnsureFile(root,a,open,cancel,report);
                done+=a.Size;report(a.Size,true);
            }
            cancel.ThrowIfCancellationRequested();WriteReceipt(root,assets);
        }
    }
}
