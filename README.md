# YouTube_To_Mp3_Converter
Python application to convert YouTube video links to mp3


Requirements:
1. Python (https://www.python.org/downloads/release/python-383/)
2. PyCharm or other python IDE (https://www.jetbrains.com/pycharm/)
3. pip (https://pip.pypa.io/en/stable/installing/#installing-with-get-pip-py)


Instructions:
1. Create python project with name of your choice
2. Create imports (in terminal): 
   - <code>pip install pytube</code>
   - <code>pip install moviepy</code>
3. Copy code from main.py

Enjoy!!!<br><br>
*** In case of "raise RegexMatchError( pytube.exceptions.RegexMatchError: get_throttling_function_name: could not find match for multiple", change parser.py and cipher.py as below:<br>

Change in ...\YouTubeToMp3\venv\Lib\site-packages\pytube\parser.py line 152 to:<br>
<code>func_regex = re.compile(r"function\([^)]*\)")</code><br>

Change in ...\YouTubeToMp3\venv\Lib\site-packages\pytube\cipher.py line 273 and 274 in def get_throttling_function_name(js: str) -> str function to:<br>
<code>r'a\.[a-zA-Z]\s*&&\s*\([a-z]\s*=\s*a\.get\("n"\)\)\s*&&.*?\|\|\s*([a-z]+)',</code><br>
<code>r'\([a-z]\s*=\s*([a-zA-Z0-9$]+)(\[\d+\])?\([a-z]\)',</code><br>
<code>r'\([a-z]\s*=\s*([a-zA-Z0-9$]+)(\[\d+\])\([a-z]\)',</code><br>


and in line 289 to:<br>
<code>nfunc=re.escape(function_match.group(1))),</code> ***<br>

*** In case of "urllib.error.HTTPError: HTTP Error 404: Not Found", upgrade pytube to newer version by run in terminal:<br/>
<code>python -m pip install --upgrade pytube</code> ***

*** In case of "pytube.exceptions.AgeRestrictedError: vvDogoFw4B8 is age restricted, and can't be accessed without logging in."<br/>
change line 253 in file <code>\_\_main\_\_.py</code> from <code>client='ANDROID_EMBED'</code> to <code>client='ANDROID_CREATOR'</code><br/>
change line 223 in file <code>innertube.py</code> from <code>client='ANDROID_EMBED'</code> to <code>client='ANDROID_CREATOR'</code>***<br/><br/>

*** In case of "urllib.error.HTTPError: HTTP Error 400: Bad Request"<br/>
in terminal:<br/>
1. First uninstall your pytube using pip: <code>pip uninstall pytube</code><br/>
2. Clear pip cache: <code>pip cache purge</code><br/>
3. Install pytube again: <code>pip install pytube</code> ***<br/>
