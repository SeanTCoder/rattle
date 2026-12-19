"""Direct Wasm emitter for a deliberately small Rattle syntax subset."""
from pathlib import Path
import re

def u(n):
    assert n >= 0
    return bytes([(n & 127) | 128])+u(n>>7) if n>=128 else bytes([n])
def si(n):
    b=n&127; q=n>>7
    return bytes([b]) if (q==0 and b<64) or (q==-1 and b>=64) else bytes([b|128])+si(q)
def seq(parts):
    return u(len(parts))+b''.join(parts)
def name(s):
    a=s.encode(); return u(len(a))+a
def section(i,p):
    return bytes([i])+u(len(p))+p
RANGES=[('||',),('&&',),('|',),('^',),('&',),('==','!='),('<','<=','>','>='),('+','-'),('*','/','%')]
OPS={'+':0x6a,'-':0x6b,'*':0x6c,'/':0x6d,'%':0x6f,'&':0x71,'|':0x72,'^':0x73,'==':0x46,'!=':0x47,'<':0x48,'>':0x4a,'<=':0x4c,'>=':0x4e}
I=b'\x7f'
def tc(n):
    if n>2147483647: raise ValueError('integer outside signed i32')
    return b'\x41'+si(n)
class Parser:
    def __init__(self,s):
        s=re.sub(r'//[^\n]*','',s)
        toks=re.compile(r'\s+|->|==|!=|<=|>=|&&|\|\||[a-zA-Z_]\w*|[0-9]+|[+*/%&|^<>=!,;:{}()\[\]-]')
        self.t=[]; end=0
        for m in toks.finditer(s):
            if m.start()!=end: raise ValueError('unsupported token at '+repr(s[end:m.start()]))
            if not m.group().isspace(): self.t.append(m.group())
            end=m.end()
        if end!=len(s): raise ValueError('trailing unsupported source')
        self.t.append('EOF');self.n=0;self.fn=[]
    def peek(self):return self.t[self.n]
    def take(self,s=None):
        t=self.peek()
        if t=='EOF' or (s is not None and s!=t):raise ValueError(f'expected {s}, got {t}')
        self.n+=1;return t
    def opt(self,s):
        if self.peek()!=s:return False
        self.take(s);return True
    def ident(self):
        s=self.take()
        if not re.fullmatch(r'[A-Za-z_]\w*',s):raise ValueError('expected identifier')
        return s
    def typ(self):
        if self.opt('&'):
            mut=self.opt('mut');self.take('[');self.take('i32');self.take(';');self.take('16384');self.take(']')
            return 'mutref' if mut else 'ref'
        self.take('i32');return 'i32'
    def expr(self,precedence=0):
        if self.opt('('): result=self.expr();self.take(')')
        elif self.opt('-'):result=('neg',self.expr(9))
        elif self.opt('!'):result=('not',self.expr(9))
        elif self.peek().isdigit():result=('num',int(self.take()))
        else:
            a=self.ident();result=('var',a)
            if self.opt('('):
                ps=[]
                if self.peek()!=')':
                    while True:
                        ps.append(self.expr())
                        if not self.opt(','):break
                self.take(')');result=('call',a,ps)
            elif self.opt('['):
                b=self.expr();self.take('as');self.take('usize');self.take(']')
                result=('load',a,b)
        while True:
            op=self.peek();p=next((i for i,ops in enumerate(RANGES) if op in ops),-1)
            if p<precedence:break
            self.take();result=('bin',op,result,self.expr(p+1))
        return result
    def block(self):
        self.take('{'); out=[]
        while not self.opt('}'):
            if self.opt('let'):
                mut=self.opt('mut'); n=self.ident();self.take(':');self.take('i32');self.take('=');out.append(('let',n,self.expr(),mut));self.take(';')
            elif self.opt('return'):
                out.append(('return',self.expr()));self.take(';')
            elif self.opt('if'):
                a=self.expr();b=self.block(); c=self.block() if self.opt('else') else []
                out.append(('if',a,b,c))
            elif self.opt('while'):
                a=self.expr();out.append(('while',a,self.block()))
            else:
                n=self.ident()
                if self.opt('['):
                    i=self.expr();self.take('as');self.take('usize');self.take(']');self.take('=');out.append(('store',n,i,self.expr()))
                else:
                    self.take('=');out.append(('set',n,self.expr()))
                self.take(';')
        return out
    def parse(self):
        while self.peek()!='EOF':
            pub=self.opt('pub');self.take('fn');n=self.ident();self.take('(');params=[]
            if self.peek()!=')':
                while True:
                    a=self.ident();self.take(':');params.append((a,self.typ()))
                    if not self.opt(','):break
            self.take(')');self.take('->');self.take('i32')
            self.fn.append((n,pub,params,self.block()))
        return self.fn

def compile_rt(s):
    fns=Parser(s).parse(); known={n:(i,len(args)) for i,(n,_,args,_) in enumerate(fns)}
    if not fns or len(known)!=len(fns):raise ValueError('empty source or duplicate function')
    def function(fn):
        _,_,args,body=fn; scopes=[{}]; locals_n=0
        for i,(n,t) in enumerate(args):
            if n in scopes[0]:raise ValueError('duplicate param')
            scopes[0][n]=(i,t,False)
        def var(n):
            for sc in reversed(scopes):
                if n in sc:return sc[n]
            raise ValueError('unknown variable '+n)
        def addr(n,a,write=False):
            i,t,_=var(n)
            if t not in ('ref','mutref') or (write and t!='mutref'):raise ValueError('array reference required')
            # Convert indices to addresses only after checking bounds (avoids wraparound).
            # A dedicated helper traps on bad reference windows.
            return b'\x20'+u(i)+emit(a)+b'\x10'+u(len(fns))
        def emit(e):
            k=e[0]
            if k=='num':return tc(e[1])
            if k=='var':
                i,t,_=var(e[1])
                if t!='i32':raise ValueError('references only supported as array receivers')
                return b'\x20'+u(i)
            if k=='load':return addr(e[1],e[2])+b'\x28\x02\x00'
            if k=='neg':return tc(0)+emit(e[1])+b'\x6b'
            if k=='not':return emit(e[1])+b'\x45'
            if k=='call':
                i,count=known[e[1]]
                if len(e[2])!=count or any(t!='i32' for _,t in fns[i][2]):raise ValueError('call signature not supported')
                return b''.join(emit(z) for z in e[2])+b'\x10'+u(i)
            o=e[1];a=emit(e[2]);b=emit(e[3])
            if o=='&&':return a+b'\x04\x7f'+b+b'\x45\x45\x05'+tc(0)+b'\x0b'
            if o=='||':return a+b'\x04\x7f'+tc(1)+b'\x05'+b+b'\x45\x45\x0b'
            return a+b+bytes([OPS[o]])
        def block(items):
            nonlocal locals_n
            scopes.append({}); out=b''
            for item in items:
                k,*v=item
                if k=='let':
                    n,e,mut=v;code=emit(e)
                    if n in scopes[-1]:raise ValueError('same-scope redeclaration')
                    i=len(args)+locals_n;locals_n+=1;scopes[-1][n]=(i,'i32',mut)
                    out+=code+b'\x21'+u(i)
                if k=='set':
                    n,e=v;i,t,mut=var(n)
                    if not mut or t!='i32':raise ValueError('assignment needs mutable scalar')
                    out+=emit(e)+b'\x21'+u(i)
                if k=='store':out+=addr(v[0],v[1],True)+emit(v[2])+b'\x36\x02\x00'
                if k=='return':out+=emit(v[0])+b'\x0f'
                if k=='if':out+=emit(v[0])+b'\x04\x40'+block(v[1])+(b'\x05'+block(v[2]) if v[2] else b'')+b'\x0b'
                if k=='while':out+=b'\x02\x40\x03\x40'+emit(v[0])+b'\x45\x0d\x01'+block(v[1])+b'\x0c\x00\x0b\x0b'
            scopes.pop();return out
        b=block(body)+b'\x00\x0b'
        return (b'\x01'+u(locals_n)+I if locals_n else b'\x00')+b
    # The one-page board consumes the entire memory. Ref base must equal zero.
    helper=(b'\x00\x20\x00\x04\x40\x00\x0b\x20\x01'+tc(16384)+b'\x4f\x04\x40\x00\x0b\x20\x01'+tc(4)+b'\x6c\x0b')
    arities=[len(x[2]) for x in fns]+[2];types=sorted(set(arities))
    export=[name(n)+b'\x00'+u(i) for i,(n,p,*_) in enumerate(fns) if p]
    export+=[name('memory')+b'\x02\x00']
    return b'\0asm\x01\0\0\0'+section(1,seq([b'\x60'+u(n)+I*n+b'\x01'+I for n in types]))+section(3,seq([u(types.index(a)) for a in arities]))+section(5,b'\x01\x01\x01\x01')+section(7,seq(export))+section(10,seq([u(len(x))+x for x in [*(function(f) for f in fns),helper]]))
if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    module = compile_rt(args.source.read_text(encoding='utf-8'))
    args.output.write_bytes(module)
    print(f'{args.source.name} -> {args.output.name} ({len(module)} bytes)')
