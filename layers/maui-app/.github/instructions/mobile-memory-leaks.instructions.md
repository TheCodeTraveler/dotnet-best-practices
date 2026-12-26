---
description: 'Memory leaks in .NET MAUI on iOS and Mac Catalyst: circular references and event subscriptions'
applyTo: '**/*.cs'
---

# Memory Leaks on iOS and Mac Catalyst

## Don't let two objects hold each other

On iOS and Mac Catalyst, avoid two objects that hold each other strongly when one is an `NSObject` (every `UIView` is one). Events count too: the publisher holds the subscriber.

* Use a static event handler when the handler needs no instance state.
* Otherwise subscribe a small helper object that isn't an `NSObject` and holds only a weak reference back.
* In a handler, connect in `ConnectHandler` and disconnect in `DisconnectHandler`.

Why: reference counting and the garbage collector together can keep both objects alive forever.

Here the view holds the picker, and the picker's event holds the view. Neither is freed:

```csharp
public sealed class LeakingView : UIView
{
    readonly UIDatePicker picker = new();

    public LeakingView()
    {
        AddSubview(picker);
        picker.ValueChanged += HandleValueChanged;
    }

    void HandleValueChanged(object? sender, EventArgs e) => SetNeedsLayout();
}
```

A helper object breaks the circle:

```csharp
public sealed class FixedView : UIView
{
    readonly UIDatePicker picker = new();

    public FixedView()
    {
        AddSubview(picker);
        picker.ValueChanged += new ValueChangedProxy(this).HandleValueChanged;
    }

    sealed class ValueChangedProxy(FixedView view)
    {
        readonly WeakReference<FixedView> weakView = new(view);

        public void HandleValueChanged(object? sender, EventArgs e)
        {
            if (weakView.TryGetTarget(out var target))
            {
                target.SetNeedsLayout();
            }
        }
    }
}
```

In a handler, the helper holds the virtual view weakly and never holds the handler:

```csharp
public interface IDayPicker : IView
{
    void DayChanged();
}

public partial class DayPickerHandler() : ViewHandler<IDayPicker, UIDatePicker>(ViewMapper)
{
    readonly Proxy proxy = new();

    protected override UIDatePicker CreatePlatformView() => new();

    protected override void ConnectHandler(UIDatePicker platformView)
    {
        base.ConnectHandler(platformView);
        proxy.Connect(VirtualView, platformView);
    }

    protected override void DisconnectHandler(UIDatePicker platformView)
    {
        proxy.Disconnect(platformView);
        base.DisconnectHandler(platformView);
    }

    sealed class Proxy
    {
        WeakReference<IDayPicker>? weakVirtualView;

        public void Connect(IDayPicker virtualView, UIDatePicker platformView)
        {
            weakVirtualView = new(virtualView);
            platformView.ValueChanged += HandleValueChanged;
        }

        public void Disconnect(UIDatePicker platformView)
        {
            platformView.ValueChanged -= HandleValueChanged;
            weakVirtualView = null;
        }

        void HandleValueChanged(object? sender, EventArgs e)
        {
            if (weakVirtualView is not null && weakVirtualView.TryGetTarget(out var virtualView))
            {
                virtualView.DayChanged();
            }
        }
    }
}
```

More: [Memory Leaks in the .NET MAUI wiki](https://github.com/dotnet/maui/wiki/Memory-Leaks).
