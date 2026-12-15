"""Playlist-mode simulated end-to-end tests (no real YouTube/MacWhisper)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_lingq_videos import FAKE_TOOL

PLAYLIST_STUB = '''if p == 'yt-dlp' and '--flat-playlist' in args and '-J' in args:
    print(json.dumps({'_type':'playlist','id':'PLTEST123',
       'title':'Korean conversations / 일상',
       'entries':[
          {'id':'both','title':'Lesson one: Coffee'},
          {'id':'auto','title':'Lesson two: Travel'},
          {'id':'missing','title':'Lesson three: Office'}
       ]}))
    sys.exit(0)
'''

class PlaylistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bin_dir = self.root/'bin';bin_dir.mkdir()
        stub = bin_dir/'stub'
        stub.write_text(FAKE_TOOL.replace("if p == 'yt-dlp':", PLAYLIST_STUB + "if p == 'yt-dlp':", 1).replace(
            "if '--skip-download' in args:\n        code",
            "if '--skip-download' in args:\n"
            "        if os.environ.get('FAKE_MANUAL_FAIL') and '--write-subs' in args: sys.exit(90)\n"
            "        code"))
        stub.chmod(0o755)
        for cmd in ('yt-dlp','ffmpeg','ffprobe','mw'):
            (bin_dir/cmd).symlink_to(stub)
        self.log = self.root/'tools.log'
        self.env = os.environ.copy()
        self.env['PATH'] = str(bin_dir)+os.pathsep+self.env.get('PATH','')
        self.env['FAKE_TOOL_LOG'] = str(self.log)
        self.out = self.root/'Lingq_Videos'
        self.script = Path(__file__).with_name('lingq_videos.py')

    def run_script(self,*args,env=None):
        return subprocess.run([sys.executable,str(self.script),
                               '--output-dir',str(self.out),*args],
                              capture_output=True,text=True,env=env or self.env)

    def playlist_folder(self):
        matches = list(self.out.glob('*__PLTEST123'))
        self.assertEqual(len(matches),1,matches)
        return matches[0]

    def test_playlist_type_folders_matching_pairs_and_url_index(self):
        result = self.run_script('--playlist', 'https://www.youtube.com/playlist?list=PLTEST123',
                                 '--language','ko')
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
        folder=self.playlist_folder()
        bulk=folder/'LingQ_Bulk_Import'
        self.assertEqual(len(list(bulk.iterdir())),6)
        self.assertEqual(len(list(bulk.glob('*.mp3'))),3)
        stems={f.stem for f in bulk.glob('*.mp3')}
        self.assertEqual(stems,{f.stem for f in bulk.glob('*.srt')})
        self.assertEqual(len(stems),3)
        self.assertIn('Mi Historia 오늘의 이야기', stems)
        self.assertTrue(any('[auto]' in s for s in stems))
        # Every folder is organized by type; metadata and QA files are elsewhere.
        self.assertTrue(all(f.suffix in ('.mp3','.srt') for f in bulk.iterdir()))
        for name in ('MP3','MacWhisper_LingQ_SRT','MacWhisper_Original_JSON',
                     'MacWhisper_Original_SRT','YouTube_Auto_Original_SRT',
                     'YouTube_Manual_Original_SRT','Text_Backups/MacWhisper',
                     'Reports'):
            self.assertTrue((folder/name).is_dir(),name)
        self.assertEqual(len(list((folder/'MacWhisper_Original_JSON').glob('*.json'))),3)
        self.assertEqual(len(list((folder/'MacWhisper_Original_SRT').glob('*.srt'))),3)
        self.assertEqual(len(list((folder/'YouTube_Manual_Original_SRT').glob('*.srt'))),1)
        self.assertEqual(len(list((folder/'YouTube_Auto_Original_SRT').glob('*.srt'))),2)
        self.assertEqual(len(list((folder/'YouTube_Auto_LingQ_SRT').glob('*.srt'))),2)
        for stem in stems:
            expected = ('YouTube_Manual_LingQ_SRT' if stem == 'Mi Historia 오늘의 이야기'
                        else 'MacWhisper_LingQ_SRT')
            self.assertEqual((bulk/(stem+'.srt')).read_text(),
                             (folder/expected/(stem+'.srt')).read_text())
            report = json.loads((folder/'Reports'/(stem+'.json')).read_text())
            self.assertEqual(report['import_source'], 'YOUTUBE_MANUAL' if stem == 'Mi Historia 오늘의 이야기' else 'MACWHISPER')
            self.assertEqual(report['import_subtitles'], f'LingQ_Bulk_Import/{stem}.srt')
        self.assertIn('MANUAL:', (bulk/'Mi Historia 오늘의 이야기.srt').read_text())
        self.assertNotIn('AUTOMATIC:', (bulk/'Mi Historia 오늘의 이야기.srt').read_text())
        urls=(folder/'playlist_episodes.txt').read_text()
        for vid in ('both','auto','missing'):
            self.assertIn(f'https://www.youtube.com/watch?v={vid}',urls)
        self.assertEqual(urls.count('https://'),3)
        self.assertNotIn('.mp4', '\n'.join(f.name for f in folder.rglob('*')))
        report=json.loads((folder/'Reports/_playlist_report.json').read_text())
        self.assertEqual((report['complete'],report['partial_or_failed']),(3,0))
        logs=[json.loads(s) for s in self.log.read_text().splitlines()]
        mw=[s for s in logs if s[0]=='mw']
        self.assertEqual(len(mw),3)
        self.assertTrue(all('--speakers' in s for s in mw))
        self.assertTrue(any('--flat-playlist' in s for s in logs))
        self.assertEqual(len([s for s in logs if '--extract-audio' in s]),3)
        # Rerun preserves names, doesn't redownload or retranscribe.
        again=self.run_script('--pl','https://www.youtube.com/playlist?list=PLTEST123')
        self.assertEqual(again.returncode,0,again.stderr)
        after=[json.loads(s) for s in self.log.read_text().splitlines()]
        self.assertEqual(len([s for s in after if s[0]=='mw']),3)
        self.assertEqual(len([s for s in after if '--extract-audio' in s]),3)
        self.assertEqual(stems,{f.stem for f in bulk.glob('*.mp3')})
        self.assertEqual((bulk/'Mi Historia 오늘의 이야기.srt').read_text(),
                         (folder/'YouTube_Manual_LingQ_SRT/Mi Historia 오늘의 이야기.srt').read_text())
        force=self.run_script('--pl','https://www.youtube.com/playlist?list=PLTEST123','--force')
        self.assertEqual(force.returncode,0,force.stderr)
        newlogs=[json.loads(s) for s in self.log.read_text().splitlines()]
        self.assertEqual(len([s for s in newlogs if s[0]=='mw']),6)
        # Even --force must not replace manual subtitles with MacWhisper.
        self.assertEqual((bulk/'Mi Historia 오늘의 이야기.srt').read_text(),
                         (folder/'YouTube_Manual_LingQ_SRT/Mi Historia 오늘의 이야기.srt').read_text())

    def test_macwhisper_failure_preserves_youtube_and_others(self):
        env=self.env.copy();env['FAKE_MW_FAIL_VIDEO_ID']='[auto]'
        result=self.run_script('--pl','https://www.youtube.com/playlist?list=PLTEST123',env=env)
        self.assertEqual(result.returncode,1,result.stdout+'\n'+result.stderr)
        folder=self.playlist_folder()
        report=json.loads((folder/'Reports/_playlist_report.json').read_text())
        self.assertEqual(report['partial_or_failed'],1)
        self.assertEqual(len(list((folder/'YouTube_Auto_Original_SRT').glob('*.srt'))),2)
        self.assertEqual(len(list((folder/'LingQ_Bulk_Import').glob('*.srt'))),2)
        self.assertEqual(len(list((folder/'LingQ_Bulk_Import').glob('*.mp3'))),2)
        retry=self.run_script('--playlist','https://www.youtube.com/playlist?list=PLTEST123')
        self.assertEqual(retry.returncode,0,retry.stderr)
        self.assertEqual(len(list((folder/'LingQ_Bulk_Import').glob('*.mp3'))),3)
        self.assertEqual(len(list((folder/'LingQ_Bulk_Import').glob('*.srt'))),3)

    def test_manual_subtitle_processing_failure_falls_back_to_macwhisper(self):
        env=self.env.copy(); env['FAKE_MANUAL_FAIL']='1'
        result=self.run_script('--pl','https://www.youtube.com/playlist?list=PLTEST123',env=env)
        # The failed optional manual download is reported; usable MW pairs remain.
        self.assertEqual(result.returncode,1,result.stdout+'\n'+result.stderr)
        folder=self.playlist_folder()
        bulk=folder/'LingQ_Bulk_Import'
        self.assertEqual(len(list(bulk.glob('*.srt'))),3)
        self.assertEqual(len(list(bulk.glob('*.mp3'))),3)
        stem='Mi Historia 오늘의 이야기'
        self.assertEqual((bulk/(stem+'.srt')).read_text(),
                         (folder/'MacWhisper_LingQ_SRT'/(stem+'.srt')).read_text())
        report=json.loads((folder/'Reports'/(stem+'.json')).read_text())
        self.assertEqual(report['import_source'],'MACWHISPER')
        self.assertEqual(report['sources']['YOUTUBE_MANUAL']['status'],'failed')
        self.assertEqual(report['status'],'partial')

    def test_macwhisper_failure_still_imports_manual_subtitles(self):
        env=self.env.copy();env['FAKE_MW_FAIL_VIDEO_ID']='/Mi Historia 오늘의 이야기.mp3'
        result=self.run_script('--playlist','https://www.youtube.com/playlist?list=PLTEST123',env=env)
        self.assertEqual(result.returncode,1,result.stdout+'\n'+result.stderr)
        folder=self.playlist_folder()
        bulk=folder/'LingQ_Bulk_Import'
        self.assertEqual(len(list(bulk.glob('*.srt'))),3)
        stem='Mi Historia 오늘의 이야기'
        self.assertEqual((bulk/(stem+'.srt')).read_text(),
                         (folder/'YouTube_Manual_LingQ_SRT'/(stem+'.srt')).read_text())
        report=json.loads((folder/'Reports'/(stem+'.json')).read_text())
        self.assertEqual(report['import_source'],'YOUTUBE_MANUAL')
        self.assertEqual(report['sources']['MACWHISPER']['status'],'failed')
        self.assertEqual(report['status'],'partial')

class PlaylistMetadataTests(unittest.TestCase):
    def test_title_collisions_are_stable(self):
        from lingq_videos import choose_episode_stem
        names={}
        a=choose_episode_stem('abc1','Conversation One',names)
        b=choose_episode_stem('abc2','Conversation One',names)
        self.assertEqual(a,'Conversation One')
        self.assertEqual(b,'Conversation One [abc2]')
        self.assertEqual(choose_episode_stem('abc1','Renamed Video',names),a)

    def test_prevents_overwriting_transcripts_in_another_language(self):
        from unittest.mock import patch
        import lingq_videos as module
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)
            existing=base/'Old Playlist Title__PLTEST123'/'Reports'
            existing.mkdir(parents=True)
            (existing/'_playlist_config.json').write_text(json.dumps({'language':'ko'}))
            info={'id':'PLTEST123','title':'Renamed Playlist'}
            entries=[{'id':'abc','title':'Episode','url':'https://www.youtube.com/watch?v=abc'}]
            with patch.object(module,'get_playlist_info',return_value=(info, entries)):
                with self.assertRaisesRegex(module.WorkflowError,'already contains ko transcripts'):
                    module.process_playlist('https://example.com/pl',base,'es',[],False,None)

if __name__=='__main__':
    unittest.main(verbosity=2)
