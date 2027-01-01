// Narrow Chrome/Edge Native Messaging relay. It never executes a command,
// changes the registry, accesses the profile, or handles page contents.
using System;
using System.IO;
using System.IO.Pipes;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Security.AccessControl;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;
namespace Jarvis.NativeBroker {
 public static class LocalPipeIdentity {
  public static string Name(SecurityIdentifier user){
   if(user==null)throw new FrameRejected();
   byte[] hash;using(var sha=SHA256.Create())hash=sha.ComputeHash(Encoding.UTF8.GetBytes(user.Value));
   return "Jarvis.BrowserNative.v1."+BitConverter.ToString(hash).Replace("-","").ToLowerInvariant();
  }
 }
 class NativeBrokerHost {
  [DllImport("kernel32.dll",SetLastError=true)]static extern bool GetNamedPipeServerProcessId(SafePipeHandle h,out uint pid);
  [DllImport("kernel32.dll",SetLastError=true)]static extern IntPtr OpenProcess(uint access,bool inherit,uint pid);
  [DllImport("advapi32.dll",SetLastError=true)]static extern bool OpenProcessToken(IntPtr p,uint access,out IntPtr token);
  [DllImport("kernel32.dll",SetLastError=true)]static extern bool CloseHandle(IntPtr h);
  static void ServerSameUser(NamedPipeClientStream pipe,SecurityIdentifier me){
   uint pid;if(!GetNamedPipeServerProcessId(pipe.SafePipeHandle,out pid)||pid==0)throw new FrameRejected();
   IntPtr process=OpenProcess(0x1000,false,pid),token=IntPtr.Zero;
   if(process==IntPtr.Zero)throw new FrameRejected();
   try{
    if(!OpenProcessToken(process,8,out token)||token==IntPtr.Zero)throw new FrameRejected();
    using(var identity=new WindowsIdentity(token))if(!me.Equals(identity.User))throw new FrameRejected();
   }finally{if(token!=IntPtr.Zero)CloseHandle(token);CloseHandle(process);}
   uint after;if(!GetNamedPipeServerProcessId(pipe.SafePipeHandle,out after)||after!=pid)throw new FrameRejected();
  }
  static void ServerAcl(NamedPipeClientStream pipe,SecurityIdentifier me){
   PipeSecurity security=pipe.GetAccessControl();var system=new SecurityIdentifier(WellKnownSidType.LocalSystemSid,null);
   if(!me.Equals((SecurityIdentifier)security.GetOwner(typeof(SecurityIdentifier)))||!security.AreAccessRulesProtected)throw new FrameRejected();
   bool own=false;
   foreach(PipeAccessRule rule in security.GetAccessRules(true,true,typeof(SecurityIdentifier))){
    var sid=(SecurityIdentifier)rule.IdentityReference;
    if(rule.AccessControlType!=AccessControlType.Allow||(!sid.Equals(me)&&!sid.Equals(system)))throw new FrameRejected();
    if(sid.Equals(me)&&(rule.PipeAccessRights&PipeAccessRights.ReadWrite)==PipeAccessRights.ReadWrite)own=true;
   }
   if(!own)throw new FrameRejected();
  }
  static string ReadBounded(Stream input,int milliseconds){
   if(milliseconds<1)throw new TimeoutException();
   var task=Task.Factory.StartNew(()=>NativeFrame.Read(input),CancellationToken.None,TaskCreationOptions.LongRunning,TaskScheduler.Default);
   if(!task.Wait(milliseconds))throw new TimeoutException();
   return task.Result;
  }
  static int Run(string[] args,Stream input,Stream output){
   if(!NativeFrame.ExactOrigin(args))return 2;
   SecurityIdentifier me;using(var identity=WindowsIdentity.GetCurrent())me=identity.User;
   if(me==null||me.IsWellKnown(WellKnownSidType.LocalSystemSid))return 2;
   var deadline=Stopwatch.StartNew();
   try{
    using(var pipe=new NamedPipeClientStream(".",LocalPipeIdentity.Name(me),
      PipeAccessRights.ReadWrite|PipeAccessRights.ReadPermissions,PipeOptions.Asynchronous,
      TokenImpersonationLevel.Identification,HandleInheritability.None)){
     pipe.Connect(1500);
     if(!pipe.IsConnected)throw new FrameRejected();
     ServerSameUser(pipe,me);ServerAcl(pipe,me);
     // Server must separately attest this exact executable and client SID,
     // then bind subsequent frames to one native channel and local generation.
     NativeFrame.Write(pipe,NativeFrame.Canonical(new Dictionary<string,string>{{"op","hello"},{"extension",NativeFrame.ExtensionId},{"protocol",NativeFrame.Protocol},{"version",NativeFrame.Version}}));
     var hello=NativeFrame.Parse(ReadBounded(pipe,2000));
     if(hello.Count!=1||!hello.ContainsKey("status")||hello["status"]!="ready")throw new FrameRejected();
     for(int i=0;i<6;i++){
      int remaining=(int)Math.Max(0,120000-deadline.ElapsedMilliseconds);
      var raw=ReadBounded(input,Math.Min(45000,remaining));
      if(raw==null)return 0;
      var request=NativeFrame.Request(raw);
      NativeFrame.Write(pipe,NativeFrame.Canonical(request));
      remaining=(int)Math.Max(0,120000-deadline.ElapsedMilliseconds);
      var reply=NativeFrame.Response(ReadBounded(pipe,Math.Min(45000,remaining)),request["op"]);
      // Terminal ACK proves the server response has been read before it
      // disconnects the pipe (DisconnectNamedPipe discards unread bytes).
      bool terminal=reply["status"]=="bound"||reply["status"]=="revoked"||reply["status"]=="error";
      if(terminal)NativeFrame.Write(pipe,"{\"op\":\"ack\"}");
      NativeFrame.Write(output,NativeFrame.Canonical(reply));
      if(terminal)return 0;
     }
     return 0;
    }
   }catch(TimeoutException){try{NativeFrame.Write(output,NativeFrame.Error("APP_OFFLINE"));}catch{}return 1;}
    catch(IOException){try{NativeFrame.Write(output,NativeFrame.Error("APP_OFFLINE"));}catch{}return 1;}
    catch{try{NativeFrame.Write(output,NativeFrame.Error("NATIVE_FRAME_REJECTED"));}catch{}return 1;}
  }
  static int Main(string[] args){return Run(args,Console.OpenStandardInput(),Console.OpenStandardOutput());}
 }
}
