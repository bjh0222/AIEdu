"""Offline integration. Install training-compiler with npm ci before running these tests."""
import pytest

from app.v2.contracts import DomainError
from app.v2.training_cpp import access, assess, same, variants
from app.v2.training_wasm import compile_cpp, run


def test_checker_and_generation():
    assert same("1.00", "1", "float")
    assert not same("1.00", "1", "tokens")
    assert not same("1", "nan", "float")
    assert not same("1", "inf", "float")
    assert not same("2 1", "2", "tokens")
    assert {"1","-1","11"} <= set(variants("10"))


def test_compiler_limits_and_diagnostics():
    with pytest.raises(DomainError) as err:
        compile_cpp("int main( {}")
    assert "main.cpp" in err.value.details["diagnostic"]
    module=compile_cpp("int main(){volatile unsigned x=0;while(true){++x;}}")
    assert run(module,"",100000)["status"]=="limit"
    module=compile_cpp('#include <cstdio>\nint main(){printf("%d",fopen("main.cpp","r")==nullptr);}')
    assert run(module,"")["output"]=="1"


def test_long_double_printing():
    source = '#include <iostream>\n#include <iomanip>\nint main(){long double x=1.25L;std::cout<<std::fixed<<std::setprecision(2)<<x;}'
    assert run(compile_cpp(source), "")["output"] == "1.25"


def test_replay_and_hidden_cases():
    src='#include <bits/stdc++.h>\nusing namespace std;int main(){int n;cin>>n;cout<<n;}'
    validator='#include <iostream>\nusing namespace std;int main(){int n;string s;cout<<bool(cin>>n && n>0 && n<=9 && !(cin>>s));}'
    b=dict(title="fixture",statement="fixture",reference=src,starter="int main(){}",
           validator=validator,checker="tokens",inputs=["1","5","9"])
    p=assess(b)
    assert len(p["checks"])>3 and assess(b)==p
    package=dict(problems=[p],problem=dict(problems=[b]))
    assert "reference" not in str(access(package,None))
    result=access(package,dict(code=src,action="submit"))
    assert all(row["status"]=="ok" for row in result)
    assert all("output" not in row for row in result[2:])
    with pytest.raises(DomainError):
        access(package,dict(code=src,action="run",custom="2 3"))
    with pytest.raises(DomainError):
        assess(dict(b,sample_outputs=["wrong"]))
