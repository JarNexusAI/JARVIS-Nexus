using System;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;

// Exact inherited process identity + two-phase acknowledgement/commit.
// No process reopen by PID, termination rights, kill or arbitrary sleep.
internal sealed class RestartHandoff {
    const string Prefix="--restart-handoff=";
    const uint WAIT_OBJECT_0=0, WAIT_TIMEOUT=258;
    const uint CommitTimeout=8000, ExitTimeout=20000;
    readonly uint pid;
    readonly ulong created;
    readonly IntPtr process,ready,commit,cancel;
    private RestartHandoff(uint pid,ulong created,IntPtr process,IntPtr ready,IntPtr commit,IntPtr cancel){
        this.pid=pid;this.created=created;this.process=process;this.ready=ready;this.commit=commit;this.cancel=cancel;
    }
    static Exception Failure(){return new InvalidOperationException("\u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a JARVIS \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041d\u043e\u0432\u044b\u0439 \u044d\u043a\u0437\u0435\u043c\u043f\u043b\u044f\u0440 \u043d\u0435 \u0431\u0443\u0434\u0435\u0442 \u0437\u0430\u043f\u0443\u0449\u0435\u043d.");}
    static bool Hex(string value,out ulong number){
        number=0;
        if(String.IsNullOrEmpty(value)||value.Length>16||value.Length>1&&value[0]=='0')return false;
        foreach(char c in value)if(!((c>='0'&&c<='9')||(c>='a'&&c<='f')))return false;
        return UInt64.TryParse(value,NumberStyles.AllowHexSpecifier,CultureInfo.InvariantCulture,out number)&&number!=0;
    }
    internal static RestartHandoff Parse(string[] args){
        string encoded=null;
        foreach(string arg in args){
            if(!arg.StartsWith("--restart-handoff",StringComparison.OrdinalIgnoreCase))continue;
            if(encoded!=null||!arg.StartsWith(Prefix,StringComparison.Ordinal))throw Failure();
            encoded=arg.Substring(Prefix.Length);
        }
        if(encoded==null)return null;
        string[] parts=encoded.Split(':');
        uint id;
        ulong stamp;
        if(parts.Length!=6||parts[0].Length==0||parts[0].Length>10||parts[0][0]=='0'||
           !UInt32.TryParse(parts[0],NumberStyles.None,CultureInfo.InvariantCulture,out id)||id==0||
           !Hex(parts[1],out stamp))throw Failure();
        IntPtr[] handles=new IntPtr[4];
        var distinct=new HashSet<long>();
        for(int i=0;i<handles.Length;i++){
            ulong value;
            if(!Hex(parts[i+2],out value)||value>Int64.MaxValue||!distinct.Add((long)value))throw Failure();
            handles[i]=new IntPtr((long)value);
        }
        return new RestartHandoff(id,stamp,handles[0],handles[1],handles[2],handles[3]);
    }
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint GetProcessId(IntPtr process);
    [DllImport("kernel32.dll",SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)]
    static extern bool GetProcessTimes(IntPtr process,out System.Runtime.InteropServices.ComTypes.FILETIME creation,
        out System.Runtime.InteropServices.ComTypes.FILETIME exit,out System.Runtime.InteropServices.ComTypes.FILETIME kernel,
        out System.Runtime.InteropServices.ComTypes.FILETIME user);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint WaitForSingleObject(IntPtr obj,uint milliseconds);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint WaitForMultipleObjects(uint count,IntPtr[] handles,
        [MarshalAs(UnmanagedType.Bool)] bool waitAll,uint milliseconds);
    [DllImport("kernel32.dll",SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)] static extern bool SetEvent(IntPtr evt);
    [DllImport("kernel32.dll",SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)] static extern bool CloseHandle(IntPtr obj);
    static ulong Stamp(System.Runtime.InteropServices.ComTypes.FILETIME time){
        return ((ulong)(uint)time.dwHighDateTime<<32)|(uint)time.dwLowDateTime;
    }
    internal void WaitForPrevious(){
        // Inherited process handle refers to the original kernel object even
        // if numeric PID is reused later. Validate both PID and creation time.
        System.Runtime.InteropServices.ComTypes.FILETIME creation,exit,kernel,user;
        if(GetProcessId(process)!=pid||!GetProcessTimes(process,out creation,out exit,out kernel,out user)||Stamp(creation)!=created)
            throw Failure();
        if(WaitForSingleObject(process,0)!=WAIT_TIMEOUT||WaitForSingleObject(ready,0)!=WAIT_TIMEOUT||
           WaitForSingleObject(commit,0)!=WAIT_TIMEOUT||WaitForSingleObject(cancel,0)!=WAIT_TIMEOUT)
            throw Failure();
        if(!SetEvent(ready))throw Failure();
        // Accepted only after all handle identity/state checks. Cancellation
        // always wins; commit wins over simultaneous parent exit after commit.
        try{
            if(WaitForMultipleObjects(3,new[]{cancel,commit,process},false,CommitTimeout)!=WAIT_OBJECT_0+1)
                throw Failure();
            if(WaitForMultipleObjects(2,new[]{cancel,process},false,ExitTimeout)!=WAIT_OBJECT_0+1)
                throw Failure();
            if(WaitForSingleObject(cancel,0)!=WAIT_TIMEOUT)
                throw Failure();
        }finally{
            // Close only the verified inherited copies in this launcher.
            foreach(IntPtr handle in new[]{process,ready,commit,cancel})CloseHandle(handle);
        }
    }
}
