using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Runtime.InteropServices;
using Microsoft.Win32;

internal static class SileroSpeech {
    const string EnumRegistry=@"SOFTWARE\Microsoft\Speech\Voices\TokenEnums\SileroTTS_Ru";
    const string TokenPrefix=@"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\TokenEnums\SileroTTS\";
    static readonly string[] Names={"Aidar (Russian)","Baya (Russian)","Kseniya (Russian)","Eugene (Russian)","Xenia (Russian)"};
    static string Decode(string s) { return new UTF8Encoding(false,true).GetString(Convert.FromBase64String(s)); }
    static string Encode(string s) { return Convert.ToBase64String(Encoding.UTF8.GetBytes(s)); }
    static bool Allowed(string token) {return Names.Any(n=>String.Equals(TokenPrefix+n,token,StringComparison.Ordinal));}
    static bool VendorEnumerator() {
        if (!Environment.Is64BitProcess) return false;
        using(var machine=RegistryKey.OpenBaseKey(RegistryHive.LocalMachine,RegistryView.Registry64))
        using(var user=RegistryKey.OpenBaseKey(RegistryHive.CurrentUser,RegistryView.Registry64))
        using(var token=machine.OpenSubKey(EnumRegistry)) {
            if(token==null) return false;
            Guid clsid;
            if(!Guid.TryParse(token.GetValue("CLSID") as string,out clsid) || clsid!=new Guid("A3F1E2D4-5B6C-4A8F-9E7D-0C1B2A3F4E5D"))return false;
            string cls=@"SOFTWARE\Classes\CLSID\"+clsid.ToString("B");
            // Do not accept a per-user override of the registered machine engine.
            using(var overrideClass=user.OpenSubKey(cls))
                if(overrideClass!=null)return false;
            using(var driver=machine.OpenSubKey(cls+@"\InprocServer32")) {
                string dll=driver==null?null:driver.GetValue(null) as string;
                if(String.IsNullOrWhiteSpace(dll))return false;
                dll=Path.GetFullPath(Environment.ExpandEnvironmentVariables(dll.Trim().Trim('"')));
                string expected=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"SileroTTS_Ru","bin","silero_tts_ru_sapi.dll");
                return String.Equals(dll,expected,StringComparison.OrdinalIgnoreCase) && File.Exists(dll);
            }
        }
    }
    static object Com(string progid) {
        Type type=Type.GetTypeFromProgID(progid,true);
        return Activator.CreateInstance(type);
    }
    static void Release(object value) {
        if(value!=null && Marshal.IsComObject(value))Marshal.FinalReleaseComObject(value);
    }
    static int List() {
        if(!VendorEnumerator())return 3;
        object voice=null,collection=null;
        try {
            voice=Com("SAPI.SpVoice");
            collection=((dynamic)voice).GetVoices("","");
            int count=(int)((dynamic)collection).Count;
            if(count<0 || count>256)return 4;
            foreach(string name in Names) {
                string expected=TokenPrefix+name;
                int matches=0;
                for(int i=0;i<count;i++) {
                    object token=null;
                    try {
                        token=((dynamic)collection).Item(i);
                        if(String.Equals((string)((dynamic)token).Id,expected,StringComparison.Ordinal))matches++;
                    } finally {Release(token);}
                }
                if(matches==1)Console.WriteLine(Encode(expected)+"\t"+Encode(name));
            }
            return 0;
        } finally {Release(collection);Release(voice);}
    }
    static object Find(object collection,string id) {
        object result=null;
        int count=(int)((dynamic)collection).Count;
        if(count<0 || count>256)throw new InvalidOperationException();
        for(int i=0;i<count;i++) {
            object item=null;
            try {
                item=((dynamic)collection).Item(i);
                if(!String.Equals((string)((dynamic)item).Id,id,StringComparison.Ordinal))continue;
                if(result!=null) {
                    Release(result);result=null;throw new InvalidOperationException();
                }
                result=item;item=null;
            } finally {Release(item);}
        }
        if(result==null)throw new InvalidOperationException();
        return result;
    }
    static bool Synthesize(object voice,string text,string file,string id) {
        object collection=null,token=null,selected=null,stream=null,format=null;
        bool opened=false;
        try {
            if(!Allowed(id) || !VendorEnumerator())return false;
            collection=((dynamic)voice).GetVoices("","");
            token=Find(collection,id);
            ((dynamic)voice).Voice=(dynamic)token;
            selected=((dynamic)voice).Voice;
            if(!String.Equals((string)((dynamic)selected).Id,id,StringComparison.Ordinal))return false;
            // Exact output stream owned only by this request, synchronous plain
            // text (SVSFIsNotXML); never synthesize to the system audio device.
            stream=Com("SAPI.SpFileStream");
            format=Com("SAPI.SpAudioFormat");
            ((dynamic)format).Type=26; // SAFT24kHz16BitMono
            ((dynamic)stream).Format=(dynamic)format;
            ((dynamic)stream).Open(file,3,false); // SSFMCreateForWrite
            opened=true;
            ((dynamic)voice).AllowAudioOutputFormatChangesOnNextSet=false;
            ((dynamic)voice).AudioOutputStream=(dynamic)stream;
            ((dynamic)voice).Speak(text,16); // synchronous, not XML
            ((dynamic)stream).Close();opened=false;
            return true;
        } catch { return false; }
        finally {
            if(opened)try{((dynamic)stream).Close();}catch{}
            // The selected token may share its RCW with the original token.
            // Release once explicitly; voice owns its own reference.
            if(!Object.ReferenceEquals(selected,token))Release(selected);
            Release(token);Release(collection);Release(format);Release(stream);
        }
    }
    static int Worker() {
        if(!VendorEnumerator())return 3;
        object voice=null;
        try {
            voice=Com("SAPI.SpVoice");
            Console.WriteLine("READY");Console.Out.Flush();
            string line;
            while((line=Console.ReadLine())!=null) {
                if(line=="QUIT")break;
                string[] fields=line.Split('\t');Guid request;
                if(fields.Length!=4 || !Guid.TryParseExact(fields[0],"N",out request)){
                    Console.WriteLine("BAD");Console.Out.Flush();continue;
                }
                bool ok=false;
                try {
                    string text=Decode(fields[1]),file=Decode(fields[2]),id=Decode(fields[3]);
                    if(!String.IsNullOrWhiteSpace(text) && text.Length<=3000 &&
                       !String.IsNullOrWhiteSpace(file) && Allowed(id))
                        ok=Synthesize(voice,text,file,id);
                } catch {}
                Console.WriteLine(fields[0]+(ok?"\tOK":"\tERR"));Console.Out.Flush();
                // Never reuse a voice following an uncertain COM failure.
                if(!ok)return 5;
            }
            return 0;
        } finally {Release(voice);}
    }
    static int Main(string[] args) {
        try {
            if(args.Length!=1)return 2;
            if(args[0]=="--list")return List();
            if(args[0]=="--worker")return Worker();
            return 2;
        } catch {return 1;}
    }
}

