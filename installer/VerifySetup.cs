using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
class VerifySetup {
 static string Hash(Stream s){using(var h=SHA256.Create())return BitConverter.ToString(h.ComputeHash(s)).Replace("-","").ToLowerInvariant();}
 static void Equal(Stream a,Stream b,string name){
  var x=new byte[1024*1024];var y=new byte[x.Length];long n=0;
  while(true){int count=a.Read(x,0,x.Length);int got=0;while(got<count){int r=b.Read(y,got,count-got);if(r==0)throw new Exception(name+" truncated");got+=r;}
   if(count==0){if(b.ReadByte()!=-1)throw new Exception(name+" trailing bytes");break;}
   for(int i=0;i<count;i++)if(x[i]!=y[i])throw new Exception(name+" byte mismatch");n+=count;
  }
  Console.WriteLine(name+" bytes equal: "+n);
 }
 static void Main(string[] args){
  if(args.Length!=3)throw new ArgumentException("setup archive manifest");
  // Load the freshly compiled assembly as data; never invoke Setup.Main.
  var asm=Assembly.LoadFile(Path.GetFullPath(args[0]));string[] names=asm.GetManifestResourceNames();Array.Sort(names);
  if(names.Length!=2||names[0]!="public.tsv"||names[1]!="public.zip")throw new Exception("Unexpected setup resources");
  using(var a=asm.GetManifestResourceStream("public.zip"))using(var b=File.OpenRead(args[1]))Equal(a,b,"public.zip");
  using(var a=asm.GetManifestResourceStream("public.tsv"))using(var b=File.OpenRead(args[2]))Equal(a,b,"public.tsv");
  using(var f=File.OpenRead(args[0]))Console.WriteLine("setup sha256 "+Hash(f));
 }
}
