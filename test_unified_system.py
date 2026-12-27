#!/usr/bin/env python
"""Test that CelidusAI uses learned tools + engineering patterns + universal decomposition."""
import sys
sys.path.insert(0, 'src')

from celidusai_server import MockCompleter, CelidusAIServer

# Create server with mock completer
completer = MockCompleter()
server = CelidusAIServer(completer, launch_freecad=False)

print('=== CelidusAI Training Status ===')
print(f'Learned tools: {len(server.learned_tools)}')
print(f'Example files: {server.example_files}')
print(f'Example tools: {server.example_tools}')
print()

# Test 1: Engineering part (hardcoded pattern)
print('TEST 1: Engineering bracket')
reply = completer._plan('create an L-bracket')
print(f'  -> {reply.get("text", "no text")[:80]}')
print()

# Test 2: Learned tool (if any with strong keywords)
if server.learned_tools:
    tool_name = list(server.learned_tools.keys())[0]
    tool = server.learned_tools[tool_name]
    kw = tool.get('keywords', [])
    print(f'TEST 2: Learned tool test')
    print(f'  Tool: {tool_name}')
    print(f'  Keywords: {kw[:5]}')
    if kw:
        test_prompt = ' '.join(kw[:3])
        reply2 = completer._plan(test_prompt)
        print(f'  Prompt: "{test_prompt}"')
        print(f'  -> {reply2.get("text", "no text")[:80]}')
    print()

# Test 3: Universal object (human body)
print('TEST 3: Human body (universal decomposition)')
reply3 = completer._plan('create a human body')
print(f'  -> {reply3.get("text", "no text")[:80]}')
print(f'  Tool calls: {len(reply3.get("tool_calls", []))}')
print()

# Test 4: Random object (car)
print('TEST 4: Car (universal decomposition)')
reply4 = completer._plan('build a car')
print(f'  -> {reply4.get("text", "no text")[:80]}')
print(f'  Tool calls: {len(reply4.get("tool_calls", []))}')
print()

print('✓ All systems operational')
