using System;
using System.Text;
using System.Speech.Synthesis;

internal static class SpeechSynth {
    private static string Decode(string value) {
        return new UTF8Encoding(false, true).GetString(Convert.FromBase64String(value));
    }
    private static int Worker() {
        using (var speech = new SpeechSynthesizer()) {
            Console.WriteLine("READY");
            Console.Out.Flush();
            string line;
            while ((line = Console.ReadLine()) != null) {
                if (line == "QUIT") break;
                string[] fields = line.Split('\t');
                Guid request;
                if (fields.Length != 3 || !Guid.TryParseExact(fields[0], "N", out request)) {
                    Console.WriteLine("BAD");
                    Console.Out.Flush();
                    continue;
                }
                bool ok = false;
                try {
                    string text = Decode(fields[1]);
                    string file = Decode(fields[2]);
                    if (String.IsNullOrWhiteSpace(text) || String.IsNullOrWhiteSpace(file))
                        throw new ArgumentException();
                    speech.SetOutputToWaveFile(file);
                    try { speech.Speak(text); }
                    finally { speech.SetOutputToNull(); }
                    ok = true;
                }
                catch { /* Never log the request text or output filename. */ }
                Console.WriteLine(fields[0] + (ok ? "\tOK" : "\tERR"));
                Console.Out.Flush();
            }
        }
        return 0;
    }
    private static int Main(string[] args) {
        try {
            if (args.Length == 1 && args[0] == "--worker") return Worker();
            // One-shot fallback: Unicode environment variables, not shell arguments.
            string text = Environment.GetEnvironmentVariable("JT");
            string file = Environment.GetEnvironmentVariable("JW");
            if (String.IsNullOrWhiteSpace(text) || String.IsNullOrWhiteSpace(file)) return 2;
            using (var speech = new SpeechSynthesizer()) {
                speech.SetOutputToWaveFile(file);
                speech.Speak(text);
            }
            return 0;
        }
        catch (Exception ex) {
            Console.Error.WriteLine(ex.GetType().Name);
            return 1;
        }
    }
}
