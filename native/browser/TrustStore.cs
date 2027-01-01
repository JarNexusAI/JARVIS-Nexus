// Windows current-user protected browser-association persistence.
// Isolated component: no browser, registry, HTTP, user profile, or execution integration.
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Security.Cryptography;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
using System.Text.RegularExpressions;

namespace Jarvis.BrowserTrust {
 internal sealed class TrustUnavailable : Exception {
  public TrustUnavailable() : base("TRUST_UNAVAILABLE") {}
 }
 public sealed class Association {
  public readonly string Profile, Extension, Epoch;
  private readonly byte[] key;
  public Association(string profile,string extension,string epoch,byte[] secret) {
   if(!Fmt.Profile.IsMatch(profile??"")||!Fmt.Extension.IsMatch(extension??"")||
      !Fmt.Epoch.IsMatch(epoch??"")||secret==null||secret.Length!=32) throw new ArgumentException("INVALID_RECORD");
   Profile=profile;Extension=extension;Epoch=epoch;key=(byte[])secret.Clone();
  }
  internal byte[] CopyKey(){return (byte[])key.Clone();}
  public override string ToString(){return "BrowserAssociation";}
 }
 internal static class Fmt {
  public static readonly Regex Profile=new Regex(@"\A[A-Za-z0-9_-]{32}\z", RegexOptions.CultureInvariant);
  public static readonly Regex Extension=new Regex(@"\A[a-p]{32}\z",RegexOptions.CultureInvariant);
  public static readonly Regex Epoch=new Regex(@"\A[0-9a-f]{64}\z",RegexOptions.CultureInvariant);
  public static string FreshEpoch(){byte[] a=new byte[32];using(var rng=RandomNumberGenerator.Create())rng.GetBytes(a);return BitConverter.ToString(a).Replace("-","").ToLowerInvariant();}
 }
 public sealed class TrustStore {
  // Dedicated app-owned directory; caller must provide its own approved path,
  // never an untrusted native-message path. Root is not created by the constructor.
  readonly string root,record,lockPath;
  readonly SecurityIdentifier user,system,administrators;
  readonly SecurityIdentifier trustedInstaller;
  static readonly byte[] Entropy=Encoding.ASCII.GetBytes("JARVIS/browser-trust/DPAPI/current-user/v1");
  static readonly byte[] Magic=Encoding.ASCII.GetBytes("JBT1");
  const int MaxCipher=8192, ActiveSize=165, TombstoneSize=69;
  sealed class State { public string Epoch;public Association Peer; }
  public TrustStore(string dedicatedPath) {
   if(string.IsNullOrWhiteSpace(dedicatedPath)||!Path.IsPathRooted(dedicatedPath))
     throw new TrustUnavailable();
   root=Path.GetFullPath(dedicatedPath).TrimEnd(Path.DirectorySeparatorChar);
   if(!Regex.IsMatch(root,@"\A[A-Za-z]:\\")||root.Substring(2).Contains(":")||new DriveInfo(Path.GetPathRoot(root)).DriveType!=DriveType.Fixed||new DriveInfo(Path.GetPathRoot(root)).DriveFormat!="NTFS")throw new TrustUnavailable();
   if(root.Length<7||Path.GetPathRoot(root).TrimEnd('\\')==root)throw new TrustUnavailable();
   record=Path.Combine(root,"association.dpapi");lockPath=Path.Combine(root,"association.lock");
   using(var identity=WindowsIdentity.GetCurrent()) user=identity.User;
   system=new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null);
   administrators=new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid,null);
   try{trustedInstaller=(SecurityIdentifier)new NTAccount("NT SERVICE","TrustedInstaller").Translate(typeof(SecurityIdentifier));}catch{trustedInstaller=null;}
   if(user==null||user.Equals(system))throw new TrustUnavailable();
  }
  static bool Reparse(string p){return (File.GetAttributes(p)&FileAttributes.ReparsePoint)!=0;}
  bool TrustedAncestor(SecurityIdentifier sid){return sid.Equals(user)||sid.Equals(system)||sid.Equals(administrators)||(trustedInstaller!=null&&sid.Equals(trustedInstaller));}
  void CheckChain(string path) {
   var p=new DirectoryInfo(path);bool direct=true;
   while(p!=null){
    if(!p.Exists||Reparse(p.FullName))throw new TrustUnavailable();
    var acl=p.GetAccessControl(AccessControlSections.Owner|AccessControlSections.Access);
    var owner=(SecurityIdentifier)acl.GetOwner(typeof(SecurityIdentifier));
    if(!TrustedAncestor(owner))throw new TrustUnavailable();
    // A parent can delete a child irrespective of the child's own DACL.
    // Administrators/system are trusted at the local OS trust boundary.
    var dangerous=FileSystemRights.DeleteSubdirectoriesAndFiles|FileSystemRights.ChangePermissions|
      FileSystemRights.TakeOwnership|FileSystemRights.Delete|FileSystemRights.WriteAttributes|FileSystemRights.WriteExtendedAttributes;
    if(direct)dangerous|=FileSystemRights.CreateFiles|FileSystemRights.CreateDirectories;
    foreach(FileSystemAccessRule rule in acl.GetAccessRules(true,true,typeof(SecurityIdentifier))){
     var sid=(SecurityIdentifier)rule.IdentityReference;
     if(rule.AccessControlType==AccessControlType.Allow&&!TrustedAncestor(sid)&&
        (rule.PropagationFlags&PropagationFlags.InheritOnly)==0&&(rule.FileSystemRights&dangerous)!=0)throw new TrustUnavailable();
    }
    direct=false;p=p.Parent;
   }
  }
  [StructLayout(LayoutKind.Sequential)]
  struct INFO {
   public uint Attributes;public System.Runtime.InteropServices.ComTypes.FILETIME Creation,Access,Write;
   public uint Volume,SizeHigh,SizeLow,Links,IndexHigh,IndexLow;
  }
  [DllImport("kernel32.dll",SetLastError=true)]
  static extern bool GetFileInformationByHandle(SafeFileHandle handle,out INFO info);
  [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
  static extern SafeFileHandle CreateFile(string path,uint access,uint share,IntPtr sec,uint create,uint flags,IntPtr template);
  static void CheckHandle(SafeFileHandle handle,bool directory){
   INFO info;
   if(handle==null||handle.IsInvalid||!GetFileInformationByHandle(handle,out info)||
      (info.Attributes&0x400)!=0||((info.Attributes&0x10)!=0)!=directory||(!directory&&info.Links!=1))
      throw new TrustUnavailable();
  }
  static SafeFileHandle LockDirectory(string path){
   // Read attributes, share read/write but never DELETE; open the reparse point itself.
   var h=CreateFile(path,0x80,3,IntPtr.Zero,3,0x02200000,IntPtr.Zero);
   try{CheckHandle(h,true);return h;}catch{if(h!=null)h.Dispose();throw;}
  }
  sealed class Lease:IDisposable {
   public SafeFileHandle Parent,Root;public FileStream File;
   public void Dispose(){if(File!=null)File.Dispose();if(Root!=null)Root.Dispose();if(Parent!=null)Parent.Dispose();}
  }
  DirectorySecurity PrivateDirectory() {
   var acl=new DirectorySecurity();acl.SetOwner(user);acl.SetAccessRuleProtection(true,false);
   foreach(var sid in new[]{user,system})
    acl.AddAccessRule(new FileSystemAccessRule(sid,FileSystemRights.FullControl,
      InheritanceFlags.ContainerInherit|InheritanceFlags.ObjectInherit,PropagationFlags.None,AccessControlType.Allow));
   return acl;
  }
  void CheckAcl(FileSystemSecurity acl,bool directory) {
   if(!user.Equals((SecurityIdentifier)acl.GetOwner(typeof(SecurityIdentifier))))throw new TrustUnavailable();
   if(directory&&!acl.AreAccessRulesProtected)throw new TrustUnavailable();
   bool hasUser=false,hasSystem=false;
   foreach(FileSystemAccessRule rule in acl.GetAccessRules(true,true,typeof(SecurityIdentifier))){
    var sid=(SecurityIdentifier)rule.IdentityReference;
    if(rule.AccessControlType!=AccessControlType.Allow||(!sid.Equals(user)&&!sid.Equals(system)))throw new TrustUnavailable();
    if((rule.PropagationFlags&PropagationFlags.InheritOnly)==0&&(rule.FileSystemRights&FileSystemRights.FullControl)==FileSystemRights.FullControl){
     if(sid.Equals(user))hasUser=true;
     if(sid.Equals(system))hasSystem=true;
    }
   }
   if(!hasUser||!hasSystem)throw new TrustUnavailable();
  }
  void CheckDirectory(){
   CheckChain(Path.GetDirectoryName(root));
   if(!Directory.Exists(root)){
    if(File.Exists(root))throw new TrustUnavailable();
    Directory.CreateDirectory(root,PrivateDirectory());
   }
   if(!Directory.Exists(root)||Reparse(root))throw new TrustUnavailable();CheckAcl(Directory.GetAccessControl(root,AccessControlSections.Owner|AccessControlSections.Access),true);
  }
  void CheckFile(string path) {
   CheckDirectory();
   var file=new FileInfo(path);
   if(!file.Exists||Reparse(path)||(file.Attributes&FileAttributes.Directory)!=0)throw new TrustUnavailable();
   CheckAcl(File.GetAccessControl(path,AccessControlSections.Owner|AccessControlSections.Access),false);
  }
  // Exclusive lock in protected folder provides cross-process serialization
  // for read, create, replacement and durable revoke. No global OS handles.
  Lease Lock(){
   var lease=new Lease();
   try{
    CheckDirectory();
    lease.Parent=LockDirectory(Path.GetDirectoryName(root));lease.Root=LockDirectory(root);
    CheckDirectory();
    if(File.Exists(lockPath))CheckFile(lockPath);
    lease.File=new FileStream(lockPath,FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.None);
    CheckHandle(lease.File.SafeFileHandle,false);
    if(Reparse(lockPath))throw new TrustUnavailable();
    CheckAcl(lease.File.GetAccessControl(),false);
    return lease;
   }catch{lease.Dispose();throw;}
  }
  static bool Same(byte[] a,byte[] b){if(a==null||b==null||a.Length!=b.Length)return false;int v=0;for(int i=0;i<a.Length;i++)v|=a[i]^b[i];return v==0;}
  static string Text(byte[] bytes,int start,int length){
   for(int i=start;i<start+length;i++)if(bytes[i]>127)throw new TrustUnavailable();
   return Encoding.ASCII.GetString(bytes,start,length);
  }
  static byte[] Encode(State state) {
   if(state==null||!Fmt.Epoch.IsMatch(state.Epoch??""))throw new TrustUnavailable();
   var active=state.Peer!=null;
   byte[] raw=new byte[active?ActiveSize:TombstoneSize];Magic.CopyTo(raw,0);raw[4]=(byte)(active?1:0);
   Encoding.ASCII.GetBytes(state.Epoch).CopyTo(raw,5);
   if(active){
    Association a=state.Peer;if(a.Epoch!=state.Epoch)throw new TrustUnavailable();
    Encoding.ASCII.GetBytes(a.Profile).CopyTo(raw,69);
    Encoding.ASCII.GetBytes(a.Extension).CopyTo(raw,101);
    var key=a.CopyKey();try{key.CopyTo(raw,133);}finally{Array.Clear(key,0,key.Length);}
   }
   return raw;
  }
  static State Decode(byte[] raw){
   if(raw==null||raw.Length<TombstoneSize||!Same(raw.Take(4).ToArray(),Magic))throw new TrustUnavailable();
   byte type=raw[4];string epoch=Text(raw,5,64);
   if(!Fmt.Epoch.IsMatch(epoch))throw new TrustUnavailable();
   if(type==0&&raw.Length==TombstoneSize)return new State{Epoch=epoch};
   if(type!=1||raw.Length!=ActiveSize)throw new TrustUnavailable();
   byte[] key=new byte[32];Buffer.BlockCopy(raw,133,key,0,key.Length);
   try{return new State{Epoch=epoch,Peer=new Association(Text(raw,69,32),Text(raw,101,32),epoch,key)};}
   finally{Array.Clear(key,0,key.Length);}
  }
  State ReadLocked(){
   if(!File.Exists(record)){if(Directory.Exists(record))throw new TrustUnavailable();return null;}
   CheckFile(record);
   byte[] cipher=null,raw=null;
   try{
    using(var fs=new FileStream(record,FileMode.Open,FileAccess.Read,FileShare.Read)){
     CheckHandle(fs.SafeFileHandle,false);
     if(fs.Length<1||fs.Length>MaxCipher||Reparse(record))throw new TrustUnavailable();
     CheckAcl(fs.GetAccessControl(),false);
     cipher=new byte[(int)fs.Length];int read=0,n;while(read<cipher.Length&&(n=fs.Read(cipher,read,cipher.Length-read))>0)read+=n;
     if(read!=cipher.Length||fs.ReadByte()!=-1)throw new TrustUnavailable();
    }
    raw=ProtectedData.Unprotect(cipher,Entropy,DataProtectionScope.CurrentUser);return Decode(raw);
   }finally{if(raw!=null)Array.Clear(raw,0,raw.Length);if(cipher!=null)Array.Clear(cipher,0,cipher.Length);}
  }
  void WriteLocked(State value){
   CheckDirectory();string temp=Path.Combine(root,"association-"+Guid.NewGuid().ToString("N")+".tmp");
   byte[] raw=null,cipher=null;bool created=false;
   try{
    raw=Encode(value);cipher=ProtectedData.Protect(raw,Entropy,DataProtectionScope.CurrentUser);
    if(cipher.Length<1||cipher.Length>MaxCipher)throw new TrustUnavailable();
    using(var fs=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
     created=true;CheckHandle(fs.SafeFileHandle,false);CheckAcl(fs.GetAccessControl(),false);
     fs.Write(cipher,0,cipher.Length);fs.Flush(true);
    }
    CheckFile(temp);
    if(File.Exists(record)){CheckFile(record);File.Replace(temp,record,null);}
    else{if(Directory.Exists(record))throw new TrustUnavailable();File.Move(temp,record);}
    created=false;CheckFile(record);
    // Durable postcondition: exact epoch, state, identity and secret readback.
    var after=ReadLocked();
    if(after==null||after.Epoch!=value.Epoch||(after.Peer==null)!=(value.Peer==null))throw new TrustUnavailable();
    if(value.Peer!=null){
      var ka=value.Peer.CopyKey();var kb=after.Peer.CopyKey();
      try{if(value.Peer.Profile!=after.Peer.Profile||value.Peer.Extension!=after.Peer.Extension||!Same(ka,kb))throw new TrustUnavailable();}
      finally{Array.Clear(ka,0,ka.Length);Array.Clear(kb,0,kb.Length);}
    }
   }finally{
    if(raw!=null)Array.Clear(raw,0,raw.Length);if(cipher!=null)Array.Clear(cipher,0,cipher.Length);
    if(created&&File.Exists(temp)){try{CheckFile(temp);File.Delete(temp);}catch{}}
   }
  }
  // All externally observable failures are fixed labels. Callers may not
  // claim success unless the durable record was read back.
  public Association Read(){try{using(var l=Lock()){var s=ReadLocked();return s==null?null:s.Peer;}}catch{throw new TrustUnavailable();}}
  public string Epoch(){try{using(var l=Lock()){var s=ReadLocked();return s==null?null:s.Epoch;}}catch{throw new TrustUnavailable();}}
  public bool Install(Association next,string expectedEpoch,bool explicitApproval){
   if(!explicitApproval||next==null)return false;
   try{using(var l=Lock()){
    var current=ReadLocked();
    if((current==null?null:current.Epoch)!=expectedEpoch||next.Epoch==expectedEpoch)return false;
    // Never preserve the previous credential across explicit replacement.
    if(current!=null&&current.Peer!=null){
     byte[] old=current.Peer.CopyKey(),fresh=next.CopyKey();
     try{if(Same(old,fresh))return false;}finally{Array.Clear(old,0,old.Length);Array.Clear(fresh,0,fresh.Length);}
    }
    WriteLocked(new State{Epoch=next.Epoch,Peer=next});return true;
   }}catch{throw new TrustUnavailable();}
  }
  public bool Revoke(string expectedEpoch,bool explicitApproval){
   if(!explicitApproval||!Fmt.Epoch.IsMatch(expectedEpoch??""))return false;
   try{using(var l=Lock()){
    var current=ReadLocked();if(current==null||current.Peer==null||current.Epoch!=expectedEpoch)return false;
    WriteLocked(new State{Epoch=Fmt.FreshEpoch(),Peer=null});return true;
   }}catch{throw new TrustUnavailable();}
  }
 }
}

