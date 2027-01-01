# Third-party notices

## .NET MAUI Community Toolkit

Many of the config files and rules here started in two projects, and we adapted them:

* [.NET MAUI Community Toolkit](https://github.com/CommunityToolkit/Maui)
* [.NET MAUI Markup Community Toolkit](https://github.com/CommunityToolkit/Maui.Markup)

Adapted files:

* `layers/dotnet/.editorconfig`, the MSBuild and NuGet files of `layers/dotnet/`, its formatting scripts in `eng/`, and its workflows
* The MSBuild files under `layers/library/eng/` and `layers/maui/eng/`, and the 16 KB page check in `layers/maui/eng/`
* The templates and workflows under `layers/github/.github/`
* The rule files: `AGENTS.md`, `CONTRIBUTING.md` and the instruction files under `layers/`
* The device tests in `layers/device-tests/`: the test runner and helpers, the scripts in `eng/devices/` and the workflow
* The bot in `bots/device-tests/`, with its tests and test data

Much of the device test runner, its helpers and scripts comes from [.NET MAUI](https://github.com/dotnet/maui), by way of the .NET MAUI Community Toolkit. The copied files say where they come from, and the folders that hold them have a copy of its license, `LICENSE-dotnet-maui.txt`.

The visual runner began as [xunit/devices.xunit](https://github.com/xunit/devices.xunit) ([Apache License 2.0](https://github.com/xunit/devices.xunit/blob/master/license.txt), .NET Foundation), and .NET MAUI publishes its version under MIT.

The bot's test data in `bots/device-tests/tests/fixtures/` is taken from public files, and the `SOURCES.md` files there say from where. It includes parts of the README of [actions/runner-images](https://github.com/actions/runner-images), Copyright (c) GitHub, under the [MIT License](https://github.com/actions/runner-images/blob/main/LICENSE).

Thank you to everyone who has contributed to those projects.

Both toolkits and .NET MAUI are under this license:

```text
The MIT License (MIT)
Copyright (c) .NET Foundation and Contributors
All Rights Reserved

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```
