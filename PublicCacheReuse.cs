using System;
using System.IO;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Threading;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

// Only the exact public install hierarchy, previously published owner marker pins.
// No search elsewhere, symlink/junction traversal, profile migration, or executable hardlinks.
internal static class PublicCacheReuse {
    internal const string Marker=".jarvis-public-install-v1";
    static readonly string[] PriorVersions={"0.1.14.4","0.1.14.3"};
    static readonly string[] Archives={"d9c51562965bb8d0f77ca02f8e74d694fc197a7ebb1f778840fdc6d1deb4d4bb","9abb32fe50519bf7b41acded588d87137487c6ce8c15c93cae83e76838c9b557"};
    static readonly string[] Manifests={"1d1cd8c305842aba384c071a39db46ab24c0d561007c61be9da4a675d8f5e790","a80ab2f9c94e8e4e3234e96bb611ee7ac6376535d6c3b4881968dcd0a0d560fc"};
    static bool Ordinary(string path,bool directory){
        var a=File.GetAttributes(path);return (a&(FileAttributes.ReparsePoint|FileAttributes.Device))==0&&((a&FileAttributes.Directory)!=0)==directory;
    }
    static bool Chain(string path){
        for(var d=new DirectoryInfo(path);d!=null;d=d.Parent)if(!Ordinary(d.FullName,true))return false;
        return true;
    }
    static bool Exists(string path){try{File.GetAttributes(path);return true;}catch(FileNotFoundException){return false;}catch(DirectoryNotFoundException){return false;}}
    static string Hex(byte[] data){return BitConverter.ToString(data).Replace("-","").ToLowerInvariant();}
    static bool HashPin(string text){if(text.Length!=64)return false;foreach(char c in text)if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')))return false;return true;}
    static string[] MarkerLines(string root){
        string p=Path.Combine(root,Marker);if(!Chain(root)||!Ordinary(p,false)||new FileInfo(p).Length>512)return null;var lines=File.ReadAllLines(p);return lines.Length==4&&lines[0]=="JARVIS-NEXUS-PUBLIC-INSTALL-1"?lines:null;
    }
    internal static List<string> Roots(string destination,string localAppData){
        var result=new List<string>();
        try{
            if(String.IsNullOrEmpty(localAppData)||!Path.IsPathRooted(localAppData)||localAppData.StartsWith(@"\\",StringComparison.Ordinal))return result;
            string local=Path.GetFullPath(localAppData),parent=Path.Combine(local,"Programs","JARVIS Nexus Public"),root=Path.GetFullPath(destination);
            if(new DriveInfo(Path.GetPathRoot(root)).DriveType!=DriveType.Fixed||!String.Equals(Path.GetDirectoryName(root),parent,StringComparison.OrdinalIgnoreCase)||!Chain(root))return result;
            string[] current=MarkerLines(root);if(current==null||current[1]!=Path.GetFileName(root)||!HashPin(current[2])||!HashPin(current[3]))return result;
            for(int i=0;i<PriorVersions.Length;i++)try{
                string prior=Path.Combine(parent,PriorVersions[i]);if(String.Equals(prior,root,StringComparison.OrdinalIgnoreCase)||!Exists(prior))continue;
                string[] lines=MarkerLines(prior);if(lines!=null&&lines[1]==PriorVersions[i]&&lines[2]==Archives[i]&&lines[3]==Manifests[i])result.Add(prior);
            }catch(IOException){}catch(UnauthorizedAccessException){}catch(ArgumentException){}catch(InvalidOperationException){}
        }catch(IOException){}catch(UnauthorizedAccessException){}catch(ArgumentException){}catch(InvalidOperationException){}
        return result;
    }
    [StructLayout(LayoutKind.Sequential)] struct FileIdentity {
        public uint Attributes,CreationLow,CreationHigh,AccessLow,AccessHigh,WriteLow,WriteHigh,Volume,SizeHigh,SizeLow,Links,IndexHigh,IndexLow;
    }
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetFileInformationByHandle(SafeFileHandle handle,out FileIdentity info);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateHardLink(string newName,string existing,IntPtr security);
    static bool Same(FileStream a,FileStream b){FileIdentity x,y;return GetFileInformationByHandle(a.SafeFileHandle,out x)&&GetFileInformationByHandle(b.SafeFileHandle,out y)&&x.Volume==y.Volume&&x.IndexHigh==y.IndexHigh&&x.IndexLow==y.IndexLow&&x.SizeHigh==y.SizeHigh&&x.SizeLow==y.SizeLow;}
    static bool Matches(FileStream f,long size,string sha,CancellationToken cancel,Action<long> report){
        if(f.Length!=size)return false;long n=0;using(var h=SHA256.Create()){byte[] b=new byte[1024*1024];int count;while((count=f.Read(b,0,b.Length))!=0){cancel.ThrowIfCancellationRequested();n+=count;h.TransformBlock(b,0,count,b,0);if(report!=null)report(n);}h.TransformFinalBlock(new byte[0],0,0);cancel.ThrowIfCancellationRequested();return n==size&&Hex(h.Hash)==sha;}
    }
    static string Under(string root,string relative){string path=Path.GetFullPath(Path.Combine(root,relative.Replace('/',Path.DirectorySeparatorChar)));if(!path.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new IOException("Cache path escape.");return path;}
    static bool ModelData(string relative){return relative=="models/qwen/Qwen_Qwen3.5-2B-Q4_K_M.gguf"||relative=="models/qwen/mmproj-Qwen_Qwen3.5-2B-f16.gguf"||relative=="TinyASR/en-ru-uk.tzf";}
    static bool SmallCopy(string relative){return relative=="TinyASR/tinyasr-cli.exe"||relative=="TinyASR/upstream-notices/COPYING.txt"||relative=="TinyASR/upstream-notices/SILERO_VAD_LICENSE.txt"||relative=="TinyASR/upstream-notices/SOURCE.txt";}
    internal static bool TryReuse(List<string> roots,string destination,string relative,long size,string sha,CancellationToken cancel,Action<long> report){
        bool hardlink=ModelData(relative);if(!hardlink&&!SmallCopy(relative))throw new InvalidOperationException("Unsupported cache asset.");
        string target=Under(destination,relative),dir=Path.GetDirectoryName(target);if(Exists(target))return false;
        foreach(string root in roots){
            cancel.ThrowIfCancellationRequested();string source=Under(root,relative);
            try{
                int priorIndex=Array.IndexOf(PriorVersions,Path.GetFileName(root));
                if(priorIndex<0||!String.Equals(Path.GetDirectoryName(root),Path.GetDirectoryName(destination),StringComparison.OrdinalIgnoreCase))continue;
                string[] marker=MarkerLines(root);if(marker==null||marker[1]!=PriorVersions[priorIndex]||marker[2]!=Archives[priorIndex]||marker[3]!=Manifests[priorIndex])continue;
                if(!Chain(Path.GetDirectoryName(source))||!Ordinary(source,false)||!Chain(dir))continue;
                using(var f=new FileStream(source,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete,1024*1024,FileOptions.SequentialScan)){
                    if(!Matches(f,size,sha,cancel,report))continue;
                    string temp=target+".reuse-"+Guid.NewGuid().ToString("N")+".tmp";bool created=false;
                    try{
                        if(Exists(target)||!Chain(dir)||!Ordinary(source,false))return false;
                        if(hardlink){
                            if(!CreateHardLink(temp,source,IntPtr.Zero))continue;created=true;
                            using(var check=new FileStream(temp,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete)){
                                if(!Ordinary(temp,false)||!Same(f,check))continue;
                                cancel.ThrowIfCancellationRequested();if(!Chain(dir)||Exists(target))return false;File.Move(temp,target);created=false;
                            }
                        }else{
                            if(size>8*1024*1024||new DriveInfo(Path.GetPathRoot(destination)).AvailableFreeSpace<size+512L*1024*1024)continue;
                            f.Position=0;using(var output=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){created=true;byte[] buffer=new byte[1024*1024];int n;while((n=f.Read(buffer,0,buffer.Length))!=0){cancel.ThrowIfCancellationRequested();output.Write(buffer,0,n);}output.Flush(true);}
                            using(var check=new FileStream(temp,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete)){
                                if(!Matches(check,size,sha,cancel,null))continue;cancel.ThrowIfCancellationRequested();if(!Chain(dir)||Exists(target))return false;File.Move(temp,target);created=false;
                            }
                        }
                        return true;
                    }finally{if(created&&Chain(dir)&&Exists(temp)&&Ordinary(temp,false))File.Delete(temp);}
                }
            }catch(IOException){}catch(UnauthorizedAccessException){}catch(ArgumentException){}catch(InvalidOperationException){}
        }
        return false;
    }
}
