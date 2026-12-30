#!/usr/bin/env python3
"""Repository entry point. Invoke from any working directory with Python 3.10+."""
from pathlib import Path
import subprocess
import sys

TOOLS=Path(__file__).resolve().parents[1]/'plugins/core-stack/skills/rsi/scripts'
STAGES={'learn':str(TOOLS.parent.parent/'learn/scripts/learn.py'),
        'ablate':'ablation.py',
        'effects':str(TOOLS.parent.parent/'learn/scripts/learn_effects.py'),
        'knowledge':str(Path(__file__).resolve().with_name('knowledge.py')),
        'review':'rsi.py','trial':'trial.py','release':'release.py',
        'policy':'policy.py','utility':'utility.py','reduce':'reduction.py','portfolio':'portfolio.py'}


def main(args):
    if args and args[0]=='/learn':
        args=['learn',*args[1:]]
    if len(args)>1 and args[0]=='learn' and args[1] in ('knowledge','skill'):
        args=['learn',*args[2:],'--only',args[1]]
    if not args or args[0] in ('-h','--help'):
        print('Repository workflow: doctor, run, begin, end, result, resolve, feedback, adoption, show, status, queue, cycle')
        print('Individual tools: '+', '.join(STAGES)+' (use COMMAND --help)',flush=True)
    tool=STAGES.get(args[0] if args else None,'workflow.py')
    if not (TOOLS/tool).is_file():
        print('This command is unavailable in the installed RSI version.',file=sys.stderr)
        return 2
    return subprocess.call([sys.executable,'-B',str(TOOLS/tool),
                            *(args if tool=='workflow.py' else args[1:])])


if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
