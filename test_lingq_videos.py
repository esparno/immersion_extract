"""Unit + simulated end-to-end regression tests; external services are stubbed."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('lingq', Path(__file__).with_name('lingq_videos.py'))
lingq = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lingq)

FAKE_TOOL = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
p = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
log = os.environ.get('FAKE_TOOL_LOG')
if log:
    with open(log, 'a') as f: f.write(json.dumps([p, *args]) + '\n')
if p == 'yt-dlp':
    url = args[-1]
    kinds = {'both', 'manual', 'auto', 'missing'}
    kind = next((k for k in kinds if 'v=' + k in url), 'missing')
    if '-J' in args:
        tracks = {'ko':[{'ext':'vtt'}], 'es-419':[{'ext':'vtt'}]} if kind in ('both','manual') else {}
        auto = {'ko':[{'ext':'vtt'}], 'es':[{'ext':'vtt'}]} if kind in ('both','auto') else {}
        x = {'id':'abc'+kind, 'title':'Mi Historia / 오늘의 이야기', 'webpage_url':url,
             'subtitles':tracks, 'automatic_captions':auto}
        print(json.dumps(x)); sys.exit(0)
    path = args[args.index('--output')+1]
    if '--skip-download' in args:
        code = args[args.index('--sub-langs')+1]
        is_auto = '--write-auto-subs' in args
        if is_auto and '--no-write-subs' not in args: sys.exit(9)
        if not is_auto and '--no-write-auto-subs' not in args: sys.exit(9)
        filename = pathlib.Path(path.replace('%(ext)s', code + '.srt'))
        filename.parent.mkdir(parents=True, exist_ok=True)
        speech = 'AUTOMATIC: Eh, eh, sigo...' if is_auto else 'MANUAL: Hola, pues...'
        filename.write_text('1\n00:00:01,000 --> 00:00:03,000\n'+speech+'\n\n2\n00:00:03,100 --> 00:00:04,400\nSí, sí.\n',encoding='utf-8')
    elif '--extract-audio' in args:
        if '--audio-format' not in args or args[args.index('--audio-format')+1] != 'mp3': sys.exit(15)
        if '-f' not in args or args[args.index('-f')+1] != 'bestaudio/best': sys.exit(16)
        filename = pathlib.Path(path.replace('%(ext)s', 'mp3'))
        filename.parent.mkdir(parents=True, exist_ok=True)
        filename.write_bytes(b'FAKE MP3')
    else:
        print('Unexpected yt-dlp video download!', file=sys.stderr)
        sys.exit(17)
    sys.exit(0)
if p == 'ffprobe':
    print('4.8'); sys.exit(0)
if p == 'ffmpeg':
    pathlib.Path(args[-1]).write_bytes(b'FAKE MP3')
    sys.exit(0)
if p == 'mw':
    if 'transcribe' in args:
        if os.environ.get('FAKE_MW_FAIL_VIDEO_ID') and os.environ['FAKE_MW_FAIL_VIDEO_ID'] in args[args.index('transcribe')+1]:
            sys.stderr.write('Simulated MacWhisper failure\n'); sys.exit(99)
        filename = pathlib.Path(args[args.index('--output')+1])
        filename.write_text(json.dumps({'segments': [
            {'start':0, 'end':2200, 'text':'Um... I mean, I... I think so.', 'speaker':'Speaker 1'},
            {'start':2300, 'end':4600, 'text':'Yes, yes.', 'speaker':'Speaker 2'}
        ]}), encoding='utf-8')
        sys.exit(0)
    sys.exit(3)
print('UNKNOWN TOOL '+p,file=sys.stderr)
sys.exit(4)
'''

class UnitTests(unittest.TestCase):
    def test_select_manual_and_auto_independently(self):
        metadata = {'subtitles':{'es-419':[{'ext':'vtt'}]},
                    'automatic_captions':{'es':[{'ext':'vtt'}], 'ko':[{'ext':'vtt'}]}}
        self.assertEqual(lingq.select_subtitle(metadata,'es','manual'), 'es-419')
        self.assertEqual(lingq.select_subtitle(metadata,'es','auto'), 'es')
        self.assertIsNone(lingq.select_subtitle(metadata,'ko','manual'))
        self.assertEqual(lingq.select_subtitle(metadata,'ko','auto'), 'ko')

    def test_srt_does_not_modify_disfluencies(self):
        source = '1\n00:00:01,000 --> 00:00:02,000\nSPEAKER 1: Eh, eh, yo... yo creo.\n\n2\n00:00:02,100 --> 00:00:03,000\nSí, sí.\n'
        cues = lingq.parse_srt(source)
        self.assertEqual([c['text'] for c in cues],['Eh, eh, yo... yo creo.', 'Sí, sí.'])
        lingq.audit(cues,lingq.render_srt(cues),lingq.render_txt(cues),auto_captions=True)
        self.assertNotIn('SPEAKER',lingq.render_srt(cues))

    def test_diarized_macwhisper_preserves_overlap_without_labels(self):
        cues = lingq.parse_macwhisper_json({'segments':[
            {'start':0,'end':2100,'text':'어, 저는... 저는요', 'speaker':'Speaker 1'},
            {'start':1900,'end':3100,'text':'네, 네', 'speaker':'Speaker 2'}]})
        self.assertEqual([c['text'] for c in cues],['어, 저는... 저는요', '네, 네'])
        self.assertEqual(len(cues),2)
        self.assertNotIn('Speaker',lingq.render_srt(cues))
        with self.assertRaises(lingq.WorkflowError):
            lingq.parse_macwhisper_json({'segments':[{'start':200,'end':100,'text':'bad'}]})

    def test_readable_korean_groups_preserve_words_and_timing(self):
        # Realistic word-level segmentation, with sentence-ending single-word
        # fragments that must not be stranded in their own LingQ cue.
        words = ['오늘', '저녁에 무엇을', '먹을', '거예요?',
                 '저는', '점심에', '김밥을', '먹었어요.']
        times = [(0, 250), (400, 2200), (2400, 2600), (2800, 4300),
                 (4500, 4800), (5000, 5500), (5700, 6100), (6300, 8000)]
        cues = [{'start': start, 'end': end, 'text': word} for (start,end),word in zip(times,words)]
        merged = lingq.group_macwhisper_cues(cues, 'ko')
        self.assertEqual([x['text'] for x in merged], [
            '오늘 저녁에 무엇을 먹을 거예요?',
            '저는 점심에 김밥을 먹었어요.'
        ])
        self.assertEqual([(x['start'],x['end']) for x in merged], [(0,4300),(4500,8000)])
        self.assertEqual(' '.join(x['text'] for x in cues),' '.join(x['text'] for x in merged))
        self.assertTrue(lingq.audit(merged,lingq.render_srt(merged),lingq.render_txt(merged))['txt_srt_text_identical'])

    def test_continuous_spanish_stays_bounded_without_deleting_disfluencies(self):
        # 30 seconds with no terminal punctuation or gaps should not turn into
        # a 30-second subtitle or omit the filler / repeated words.
        segments = [
            {'start':i*1000, 'end':(i+1)*1000,
             'text': ('eh, yo... yo' if i % 4 == 0 else f'palabra{i}')}
            for i in range(30)
        ]
        grouped = lingq.group_macwhisper_cues(segments, 'es')
        self.assertGreaterEqual(len(grouped), 4)
        self.assertLessEqual(max(x['end']-x['start'] for x in grouped), 8000)
        self.assertEqual(' '.join(s['text'] for s in segments),' '.join(s['text'] for s in grouped))
        self.assertIn('eh, yo... yo',lingq.render_txt(grouped))
        self.assertEqual(grouped[-1]['end'],30000)

    def test_grouping_respects_speaker_changes_and_short_sentence_tails(self):
        words = [
            {'start': 0, 'end': 3500, 'text': '이렇게 얇고 넓게 부친 음식을', 'speaker': 'Speaker 1'},
            {'start': 3500, 'end': 7900, 'text': '전이라고도 할 수', 'speaker': 'Speaker 1'},
            {'start': 8050, 'end': 8700, 'text': '있어요.', 'speaker': 'Speaker 1'},
            {'start': 8500, 'end': 9000, 'text': '네, 네.', 'speaker': 'Speaker 2'},
        ]
        grouped = lingq.group_macwhisper_cues(words,'ko')
        self.assertEqual(len(grouped),2)
        self.assertTrue(grouped[0]['text'].endswith('할 수 있어요.'))
        self.assertEqual(grouped[0]['end'],8700)
        self.assertEqual(grouped[1]['start'],8500)
        self.assertNotIn('Speaker',lingq.render_srt(grouped))
        self.assertTrue(all('speaker' not in item for item in grouped))

    def test_text_and_time_preserved_with_long_source_segment(self):
        source = [{'start':1000,'end':13000,'text':'Aunque, eh... me parece muy interesante, sí, sí.'}]
        grouped = lingq.group_macwhisper_cues(source,'es')
        self.assertEqual(grouped,source)

    def test_prepare_text_strips_markup_and_stage_directions(self):
        self.assertEqual(lingq.prepare_text('<i>italics</i>'), 'italics')
        self.assertEqual(lingq.prepare_text('<b>bold</b> <u>underline</u>'), 'bold underline')
        self.assertEqual(lingq.prepare_text('{\\an8}positioned'), 'positioned')
        self.assertEqual(lingq.prepare_text('line one\\Nline two'), 'line one line two')
        self.assertEqual(lingq.prepare_text('caf&eacute; &amp; tea'), 'café & tea')
        self.assertEqual(lingq.prepare_text('[music]'), '')
        self.assertEqual(lingq.prepare_text('[MUSIC]'), '')
        self.assertEqual(lingq.prepare_text('♪'), '')
        self.assertEqual(lingq.prepare_text('[music]\nHello'), 'Hello')
        self.assertEqual(lingq.prepare_text('Speaker 1: Hello'), 'Hello')
        self.assertEqual(lingq.prepare_text('HABLANTE A: Hola'), 'Hola')

    def test_slug_sanitizes_path_unsafe_chars_and_caps_length(self):
        self.assertEqual(lingq.slug('Title: A/B'), 'Title A B')
        self.assertEqual(lingq.slug('  hello  '), 'hello')
        self.assertEqual(lingq.slug('...'), 'Untitled')
        self.assertEqual(lingq.slug('   '), 'Untitled')
        self.assertEqual(lingq.slug('a' * 90), 'a' * 88)
        self.assertEqual(lingq.slug('a' * 87 + ' ' + 'b' * 10), 'a' * 87)
        self.assertEqual(lingq.slug('오늘의 이야기'), '오늘의 이야기')

    def test_audit_warning_thresholds(self):
        def make_audit(text, start=0, end=1000, audio_ms=None):
            cues = [{'start': start, 'end': end, 'text': text}]
            return lingq.audit(cues, lingq.render_srt(cues), lingq.render_txt(cues), audio_ms=audio_ms)

        self.assertEqual(make_audit('Hello world')['warnings'], [])

        self.assertTrue(any('6,000' in w for w in
                            make_audit(' '.join(f'w{i}' for i in range(6001)))['warnings']))
        self.assertFalse(any('6,000' in w for w in
                             make_audit(' '.join(f'w{i}' for i in range(6000)))['warnings']))

        # Trailing silence: last speech ends very early relative to a 10-minute audio
        self.assertTrue(any('before the audio' in w for w in
                            make_audit('Hello', end=10000, audio_ms=600000)['warnings']))
        self.assertFalse(any('before the audio' in w for w in
                             make_audit('Hello', end=580000, audio_ms=600000)['warnings']))

        # Late start: first cue begins well past the 15% threshold
        self.assertTrue(any('unusually late' in w for w in
                            make_audit('Hello', start=100000, end=101000, audio_ms=600000)['warnings']))

        # No timing warnings when audio duration is unknown or under the 60 s gate
        self.assertEqual(make_audit('Hello', audio_ms=None)['warnings'], [])
        self.assertEqual(make_audit('Hello', audio_ms=30000)['warnings'], [])

class EndToEndFakeTests(unittest.TestCase):
    def setup_fake(self, root):
        bin_dir = root / 'bin'; bin_dir.mkdir()
        stub = bin_dir / 'stub'; stub.write_text(FAKE_TOOL); stub.chmod(0o755)
        for cmd in ('yt-dlp','ffmpeg','ffprobe','mw'):
            (bin_dir / cmd).symlink_to(stub)
        log = root / 'tools.log'
        env = os.environ.copy()
        env['PATH'] = str(bin_dir)+os.pathsep+env.get('PATH','')
        env['FAKE_TOOL_LOG'] = str(log)
        return log, env

    def invoke(self, url_file, output_dir, env, *options):
        script = Path(__file__).with_name('lingq_videos.py')
        return subprocess.run([sys.executable,str(script),str(url_file),'--output-dir',str(output_dir),*options],
                              text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)

    def test_youtube_reference_includes_title_url_and_is_refreshed_on_rerun(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env = self.setup_fake(root)
            urls = root / 'urls.txt'
            video_url = 'https://youtube.com/watch?v=both&list=PLabc&index=3'
            urls.write_text(video_url + '\n')
            out = root / 'Lingq_Videos'
            initial = self.invoke(urls, out, env)
            self.assertEqual(initial.returncode, 0, initial.stderr + '\n' + initial.stdout)
            reference = next(out.glob('*__abcboth')) / 'youtube_url.txt'
            expected = f'Title: Mi Historia / 오늘의 이야기\nURL: {video_url}\n'
            self.assertEqual(reference.read_text(encoding='utf-8'), expected)
            # Older versions wrote only the URL. A rerun should upgrade it, even
            # when the video/audio/ASR files are all reused from cache.
            reference.write_text(video_url + '\n', encoding='utf-8')
            rerun = self.invoke(urls, out, env)
            self.assertEqual(rerun.returncode, 0, rerun.stderr + '\n' + rerun.stdout)
            self.assertEqual(reference.read_text(encoding='utf-8'), expected)

    def test_chrome_cookie_default_short_browser_override_and_no_cookies(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log, env = self.setup_fake(root)
            urls = root/'urls.txt'
            urls.write_text('https://youtube.com/watch?v=both\n')
            out = root/'Lingq_Videos'
            for args, browser in [((), 'chrome'), (('-b', 'safari'), 'safari'),
                                  (('--browser', 'firefox'), 'firefox'),
                                  (('--no-browser-cookies',), None)]:
                log.unlink(missing_ok=True)
                result = self.invoke(urls, out, env, '--force', *args)
                self.assertEqual(result.returncode, 0, result.stderr+'\n'+result.stdout)
                yt_calls = [json.loads(line) for line in log.read_text().splitlines()
                            if json.loads(line)[0] == 'yt-dlp']
                self.assertTrue(yt_calls)
                for call in yt_calls:
                    if browser is None:
                        self.assertNotIn('--cookies-from-browser', call)
                    else:
                        self.assertIn('--cookies-from-browser', call)
                        self.assertEqual(call[call.index('--cookies-from-browser')+1], browser)

    def test_both_languages_manual_auto_and_macwhisper(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env = self.setup_fake(root)
            urls = root / 'urls.txt'
            urls.write_text('https://youtube.com/watch?v=both\n')
            out = root / 'Lingq_Videos'
            for lang, expected_model in [('ko','qwen3-asr:qwen3-asr-1.7b'),
                                          ('es','parakeet-pro:nvidia_parakeet-v3')]:
                run = self.invoke(urls,out,env,'--language',lang)
                self.assertEqual(run.returncode,0,run.stderr+'\n'+run.stdout)
                folder = next(out.glob('*__abcboth')) / lang
                self.assertFalse((folder.parent/'video.mp4').exists())
                self.assertTrue((folder.parent/'audio.mp3').is_file())
                report = json.loads((folder/'PROCESSING_REPORT.json').read_text())
                self.assertEqual(report['requested_sources'],
                                 ['YOUTUBE_MANUAL','YOUTUBE_AUTO','MACWHISPER'])
                self.assertEqual(report['status'],'complete')
                versions = []
                for source in ('YOUTUBE_MANUAL','YOUTUBE_AUTO','MACWHISPER'):
                    srt = (folder/f'LingQ_UPLOAD_{source}.srt')
                    txt = (folder/f'LingQ_BACKUP_{source}.txt')
                    self.assertTrue(srt.is_file())
                    self.assertTrue(txt.is_file())
                    self.assertEqual(report['sources'][source]['status'],'complete')
                    cues = lingq.parse_srt(srt.read_text())
                    self.assertTrue(lingq.audit(cues,lingq.render_srt(cues),txt.read_text())['txt_srt_text_identical'])
                    self.assertNotIn('-->',txt.read_text())
                    self.assertNotIn('Speaker',srt.read_text())
                    versions.append(srt.read_text())
                self.assertEqual(len(set(versions)),3)
                self.assertTrue((folder/'YouTube_MANUAL_RAW.srt').is_file())
                self.assertTrue((folder/'YouTube_AUTO_RAW.srt').is_file())
                self.assertTrue((folder/'MacWhisper_RAW.json').is_file())
                self.assertTrue((folder/'MacWhisper_ORIGINAL_SEGMENTS.srt').is_file())
                self.assertEqual(report['sources']['MACWHISPER']['original_segment_count'],2)
                self.assertEqual(report['sources']['MACWHISPER']['grouped_cue_count'],2)
                self.assertTrue(report['sources']['YOUTUBE_AUTO']['qa']['automatic_youtube_captions_used'])
                self.assertFalse(report['sources']['YOUTUBE_MANUAL']['qa']['automatic_youtube_captions_used'])
            logs = [json.loads(line) for line in log.read_text().splitlines()]
            mw = [c for c in logs if c[0]=='mw']
            self.assertEqual(len(mw),2) # one transcription per language
            self.assertTrue(all('--speakers' in c for c in mw))
            self.assertTrue(any('qwen3-asr:qwen3-asr-1.7b' in c for c in mw))
            self.assertTrue(any('parakeet-pro:nvidia_parakeet-v3' in c for c in mw))
            self.assertTrue(all('--no-playlist' in e for e in logs if e[0]=='yt-dlp'))
            audio_calls = [c for c in logs if c[0]=='yt-dlp' and '--extract-audio' in c]
            self.assertEqual(len(audio_calls), 1)  # shared MP3 reused across languages
            self.assertTrue(all('--audio-format' in c for c in audio_calls))
            self.assertFalse(any(c[0] == 'ffmpeg' for c in logs))
            before = len(logs)
            again = self.invoke(urls,out,env,'--language','es')
            self.assertEqual(again.returncode,0,again.stderr)
            added = [json.loads(x) for x in log.read_text().splitlines()][before:]
            self.assertFalse(any(e[0] == 'mw' or '--extract-audio' in e or '--skip-download' in e for e in added))
            forced = self.invoke(urls,out,env,'--language','es','--force')
            self.assertEqual(forced.returncode,0,forced.stderr)
            final_logs = [json.loads(x) for x in log.read_text().splitlines()]
            self.assertEqual(len([e for e in final_logs if e[0]=='mw']),3)

    def test_existing_audio_and_legacy_video_are_reused_without_video_download(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env = self.setup_fake(root)
            urls = root/'urls.txt'; urls.write_text('https://youtube.com/watch?v=both\n')
            out = root/'Lingq_Videos'
            folder = out/'Legacy video__abcboth'; folder.mkdir(parents=True)
            old_video = folder/'video.mp4'; old_video.write_bytes(b'EXISTING VIDEO')
            mp3 = folder/'audio.mp3'; mp3.write_bytes(b'EXISTING MP3')
            result = self.invoke(urls, out, env, '--language', 'ko')
            self.assertEqual(result.returncode, 0, result.stderr+'\n'+result.stdout)
            self.assertEqual(old_video.read_bytes(), b'EXISTING VIDEO')
            self.assertEqual(mp3.read_bytes(), b'EXISTING MP3')
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertFalse(any('--extract-audio' in c for c in calls if c[0]=='yt-dlp'))
            self.assertTrue((folder/'ko'/'LingQ_UPLOAD_MACWHISPER.srt').is_file())

    def test_download_audio_only_no_mp4_and_reuse_on_rerun(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env = self.setup_fake(root)
            urls = root/'urls.txt'; urls.write_text('https://youtube.com/watch?v=both\n')
            out = root/'Lingq_Videos'
            result = self.invoke(urls, out, env)
            self.assertEqual(result.returncode,0,result.stderr+'\n'+result.stdout)
            folder = next(out.glob('*__abcboth'))
            self.assertTrue((folder/'audio.mp3').is_file())
            self.assertFalse((folder/'video.mp4').exists())
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            audio_calls = [c for c in calls if c[0]=='yt-dlp' and '--extract-audio' in c]
            self.assertEqual(len(audio_calls),1)
            self.assertIn('bestaudio/best', audio_calls[0])
            self.assertIn('--no-playlist', audio_calls[0])
            self.assertIn('--cookies-from-browser', audio_calls[0])
            result = self.invoke(urls,out,env)
            self.assertEqual(result.returncode,0,result.stderr)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(len([c for c in calls if c[0]=='yt-dlp' and '--extract-audio' in c]),1)

    def test_missing_captions_still_transcribes_and_auto_only_downloaded(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env=self.setup_fake(root)
            urls = root/'urls.txt'; urls.write_text('https://youtube.com/watch?v=auto\nhttps://youtube.com/watch?v=missing\n')
            out = root/'Lingq_Videos'
            result = self.invoke(urls,out,env,'--language','es')
            self.assertEqual(result.returncode,0,result.stderr)
            auto = next(out.glob('*__abcauto'))/'es'
            missing = next(out.glob('*__abcmissing'))/'es'
            self.assertTrue((auto/'LingQ_UPLOAD_YOUTUBE_AUTO.srt').exists())
            self.assertFalse((auto/'LingQ_UPLOAD_YOUTUBE_MANUAL.srt').exists())
            self.assertTrue((auto/'LingQ_UPLOAD_MACWHISPER.srt').exists())
            self.assertFalse((missing/'LingQ_UPLOAD_YOUTUBE_AUTO.srt').exists())
            self.assertFalse((missing/'LingQ_UPLOAD_YOUTUBE_MANUAL.srt').exists())
            self.assertTrue((missing/'LingQ_UPLOAD_MACWHISPER.srt').exists())
            self.assertEqual(json.loads((missing/'PROCESSING_REPORT.json').read_text())['requested_sources'],['MACWHISPER'])

    def test_manual_only_captions_and_macwhisper_for_korean_and_spanish(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env=self.setup_fake(root)
            urls = root/'urls.txt'; urls.write_text('https://youtube.com/watch?v=manual\n')
            out = root/'Lingq_Videos'
            for lang in ('ko','es'):
                result = self.invoke(urls,out,env,'--language',lang)
                self.assertEqual(result.returncode,0,result.stderr)
                folder=next(out.glob('*__abcmanual'))/lang
                self.assertTrue((folder/'LingQ_UPLOAD_YOUTUBE_MANUAL.srt').is_file())
                self.assertFalse((folder/'LingQ_UPLOAD_YOUTUBE_AUTO.srt').exists())
                self.assertTrue((folder/'LingQ_UPLOAD_MACWHISPER.srt').is_file())
                report=json.loads((folder/'PROCESSING_REPORT.json').read_text())
                self.assertEqual(report['requested_sources'],['YOUTUBE_MANUAL','MACWHISPER'])

    def test_macwhisper_fails_youtube_both_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log, env = self.setup_fake(root)
            env['FAKE_MW_FAIL_VIDEO_ID'] = 'abcboth'
            urls = root / 'urls.txt'; urls.write_text('https://youtube.com/watch?v=both\n')
            out = root / 'Lingq_Videos'
            result = self.invoke(urls,out,env,'--language','es')
            self.assertEqual(result.returncode,1,result.stderr)
            lang = next(out.glob('*__abcboth')) / 'es'
            self.assertTrue((lang / 'LingQ_UPLOAD_YOUTUBE_MANUAL.srt').exists())
            self.assertTrue((lang / 'LingQ_UPLOAD_YOUTUBE_AUTO.srt').exists())
            self.assertFalse((lang / 'LingQ_UPLOAD_MACWHISPER.srt').exists())
            report = json.loads((lang / 'PROCESSING_REPORT.json').read_text())
            self.assertEqual(report['status'],'partial')
            self.assertEqual(report['sources']['MACWHISPER']['status'],'failed')

    def test_legacy_files_archived_and_default_file_works(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); log,env=self.setup_fake(root)
            script_dir = root / 'script'; script_dir.mkdir()
            shutil.copyfile(Path(__file__).with_name('lingq_videos.py'),script_dir/'lingq_videos.py')
            (script_dir/'youtube_urls.txt').write_text('https://youtube.com/watch?v=both\n')
            out = root / 'Lingq_Videos'
            lang = out / 'Example__abcboth' / 'ko'; lang.mkdir(parents=True)
            (lang/'LingQ_UPLOAD_YOUTUBE.srt').write_text('legacy data')
            result = subprocess.run([sys.executable,str(script_dir/'lingq_videos.py'),
                                     '--output-dir',str(out)], cwd=root, text=True,
                                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
            self.assertEqual(result.returncode,0,result.stderr+'\n'+result.stdout)
            self.assertTrue((lang/'Previous_Version_Files/LingQ_UPLOAD_YOUTUBE.srt').is_file())
            for label in ('YOUTUBE_MANUAL','YOUTUBE_AUTO','MACWHISPER'):
                self.assertTrue((lang/f'LingQ_UPLOAD_{label}.srt').is_file())

if __name__ == '__main__':
    unittest.main(verbosity=2)
