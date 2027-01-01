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

// As an exception in an async void event handler: no test waits for it, so only the end of the app can fail the run.
[Category(TestCategory.UiThreadException)]
public class UiThreadExceptionTests : AppTestBase
{
	[Fact]
	public async Task ThrowsWhereNothingCatches()
	{
		// Act & Assert
		await InvokeOnMainThreadAsync(Throw);
		await Task.Delay(TimeSpan.FromSeconds(5));
	}

	static async void Throw()
	{
		await Task.Yield();
		throw new InvalidOperationException("This test throws on purpose where nothing catches.");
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