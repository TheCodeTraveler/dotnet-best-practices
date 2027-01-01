namespace MyApp.DeviceTests;

// Each category breaks a run in one way. tests/device-tests.ps1 runs them one at a time and expects every run to fail.

[Category(TestCategory.Failing)]
public class FailingTests
{
	[Fact]
	public void Passes()
	{
		// Act & Assert
		Assert.True(true);
	}

	[Fact]
	public void Fails()
	{
		// Act & Assert
		Assert.Equal("expected", "actual");
	}
}

[Category(TestCategory.Crash)]
public class CrashTests
{
	[Fact]
	public void Crashes()
	{
		// Act & Assert
		Environment.FailFast("This test ends the app on purpose.");
	}
}

[Category(TestCategory.Hang)]
public class HangTests
{
	[Fact]
	public async Task NeverEnds()
	{
		// Act & Assert
		await Task.Delay(Timeout.Infinite);
	}
}

[Category(TestCategory.UiThreadHang)]
public class UiThreadHangTests : AppTestBase
{
	[Fact]
	public async Task BlocksTheUiThread()
	{
		// Act & Assert
		await InvokeOnMainThreadAsync(() => Thread.Sleep(Timeout.Infinite));
	}
}
