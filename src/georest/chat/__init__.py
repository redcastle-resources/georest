"""georest chat: a local chat with Earth data tools, in a terminal.

``georest chat`` (and ``geeviz chat``, which adds geeViz and Earth Engine)
talks to the chat model you choose, with georest's MCP server as its tools.
Install with ``pip install "georest[chat]"``. Everything here imports its
dependencies (ADK, LiteLLM, rich, prompt_toolkit, keyring) inside functions,
so ``import georest`` never needs them.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
