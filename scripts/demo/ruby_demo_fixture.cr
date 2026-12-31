# Read-only Ruby --version stand-in for isolated demo screenshot generation.
if ARGV == ["--version"] || ARGV == ["-v"]
  exe_path = Process.executable_path || raise "Missing executable path"
  version_file = File.join(File.dirname(exe_path), "ruby-version.txt")
  puts File.read(version_file).strip
else
  STDERR.puts "Unexpected Ruby demo fixture arguments: #{ARGV.inspect}"
  exit 1
end
