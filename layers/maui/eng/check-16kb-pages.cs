// Fails when a native library in an Android app may not load on a device with 16 KB memory pages. Google Play requires that
// of apps that target Android 15 or later: https://developer.android.com/guide/practices/page-sizes
// Arguments: the APK or AAB files. Run it with: dotnet run --file eng/check-16kb-pages.cs -- <app-Signed.apk>
#:property PublishAot=false
// A repository that locks its packages would get a lock file next to this one.
#:property RestorePackagesWithLockFile=false

using System.Buffers.Binary;
using System.IO.Compression;

const int sixteenKb = 16 * 1024;
const uint loadSegment = 1;
const uint relroSegment = 0x6474E552;

if (args.Length is 0)
{
	Console.Error.WriteLine("Name the APK or AAB files to check.");
	return 2;
}

var exitCode = 0;

foreach (var apkPath in args)
{
	using var apk = File.OpenRead(apkPath);
	using var archive = new ZipArchive(apk, ZipArchiveMode.Read);
	var libraryCount = 0;

	foreach (var entry in archive.Entries)
	{
		// 32-bit libraries are exempt: devices with 16 KB pages run only 64-bit code. An AAB has its libraries in base/lib.
		if (entry.FullName.Split('/') is not [.., "lib", "arm64-v8a" or "x86_64", var fileName] || !fileName.EndsWith(".so", StringComparison.Ordinal))
		{
			continue;
		}

		libraryCount++;

		using var library = new MemoryStream();
		using (var content = entry.Open())
		{
			content.CopyTo(library);
		}

		// An uncompressed library is mapped straight from the APK. ZipArchive doesn't say where its data starts, but reading
		// all of it leaves the file right after it.
		if (entry.CompressedLength == entry.Length && (apk.Position - entry.Length) % sixteenKb != 0)
		{
			Report(apkPath, $"{entry.FullName} is stored uncompressed at an offset that is not a multiple of 16 KB");
		}

		foreach (var problem in FindElfProblems(library.ToArray()))
		{
			Report(apkPath, $"{entry.FullName} {problem}");
		}
	}

	// A wrong path or a broken build must not pass.
	if (libraryCount is 0)
	{
		Report(apkPath, "has no 64-bit native library (lib/arm64-v8a or lib/x86_64)");
	}

	Console.WriteLine($"{apkPath}: {libraryCount} 64-bit native libraries checked");
}

return exitCode;

void Report(string apkPath, string problem)
{
	Console.WriteLine($"::error::{apkPath}: {problem}");
	exitCode = 1;
}

static IEnumerable<string> FindElfProblems(byte[] elf)
{
	if (elf is not [0x7F, (byte)'E', (byte)'L', (byte)'F', 2, ..])
	{
		yield return "is not a 64-bit ELF library";
		yield break;
	}

	// The offsets are those of the 64-bit ELF file header and program header.
	var headersOffset = (int)BinaryPrimitives.ReadUInt64LittleEndian(elf.AsSpan(0x20));
	var headerSize = BinaryPrimitives.ReadUInt16LittleEndian(elf.AsSpan(0x36));
	var headerCount = BinaryPrimitives.ReadUInt16LittleEndian(elf.AsSpan(0x38));
	var segments = Enumerable.Range(0, headerCount).Select(index =>
	{
		var header = elf.AsSpan(headersOffset + index * headerSize);

		return (Type: BinaryPrimitives.ReadUInt32LittleEndian(header),
			Address: BinaryPrimitives.ReadUInt64LittleEndian(header[0x10..]),
			Size: BinaryPrimitives.ReadUInt64LittleEndian(header[0x28..]),
			Alignment: BinaryPrimitives.ReadUInt64LittleEndian(header[0x30..]));
	}).ToList();
	var loads = segments.Where(segment => segment.Type is loadSegment).ToList();

	if (loads.Count is 0 || loads.Min(load => load.Alignment) < sixteenKb)
	{
		var smallest = loads.Count is 0 ? "no" : $"{loads.Min(load => load.Alignment)} bytes";
		yield return $"has a LOAD segment alignment of {smallest}, and needs 16 KB";
	}

	// Android makes the whole 16 KB page where GNU_RELRO ends read-only. Writable data after it in that page then crashes, unless
	// GNU_RELRO fills the rest of its LOAD segment.
	foreach (var relro in segments.Where(segment => segment.Type is relroSegment && (segment.Address + segment.Size) % sixteenKb != 0))
	{
		var load = loads.FirstOrDefault(load => load.Address <= relro.Address && relro.Address < load.Address + load.Size);

		if (load.Address + load.Size != relro.Address + relro.Size)
		{
			yield return "has writable data in the 16 KB page where GNU_RELRO ends";
		}
	}
}