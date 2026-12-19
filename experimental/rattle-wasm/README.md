# Experimental Rattle to WebAssembly bridge

Independent prototype, separate from the upstream compiler and proof system. Build the example with `python3 compiler.py example.rt /tmp/rattle-example.wasm`, then run `node test.mjs /tmp/rattle-example.wasm`.

This subset supports i32 functions, local variables, arithmetic and comparisons, loops, conditional control flow, and fixed-size array references using an exported one-page memory. The upstream Rattle/AnTT proof guarantees do not transfer to this implementation. Use only trusted source inputs.
