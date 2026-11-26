import os
import pickle
import subprocess


def run_bad(payload: bytes, cmd: str):
    eval("1 + 1")
    os.system(cmd)
    subprocess.run(cmd, shell=True)
    return pickle.loads(payload)
