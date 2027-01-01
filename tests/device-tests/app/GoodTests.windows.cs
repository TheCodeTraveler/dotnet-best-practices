namespace MyApp.DeviceTests;

public partial class GoodTests
{
	static string? GetPlatformText(Badge badge) => ((Microsoft.UI.Xaml.Controls.TextBlock)badge.Handler!.PlatformView!).Text;

	// The runner ends the app on an exception that nothing handles, and its handler runs before this test's.
	[Fact]
	public async Task ExceptionThatTheTestHandles_DoesNotEndTheApp()
	{
		// Arrange
		var messageSource = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
		await InvokeOnMainThreadAsync(() => Microsoft.UI.Xaml.Application.Current.UnhandledException += OnUnhandledException);

		// Act
		string message;
		try
		{
			await InvokeOnMainThreadAsync(Throw);
			message = await messageSource.Task.WaitAsync(TimeSpan.FromSeconds(10));
		}
		finally
		{
			await InvokeOnMainThreadAsync(() => Microsoft.UI.Xaml.Application.Current.UnhandledException -= OnUnhandledException);
		}

		// Assert
		Assert.Contains("This test handles its exception.", message, StringComparison.Ordinal);

		static async void Throw()
		{
			await Task.Yield();
			throw new InvalidOperationException("This test handles its exception.");
		}

		void OnUnhandledException(object sender, Microsoft.UI.Xaml.UnhandledExceptionEventArgs e)
		{
			e.Handled = true;
			messageSource.TrySetResult(e.Message);
		}
	}
}