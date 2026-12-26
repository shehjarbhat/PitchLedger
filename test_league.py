import os, tempfile, threading, json, time, unittest, http.client
import server


class League(unittest.TestCase):
    def test_workflow(self):
        with tempfile.TemporaryDirectory() as folder:
            server.DB = os.path.join(folder, 'test.sqlite')
            server.start()
            web = server.ThreadingHTTPServer(('127.0.0.1',0),server.API)
            threading.Thread(target=web.serve_forever,daemon=True).start()
            self.addCleanup(web.server_close)
            self.addCleanup(web.shutdown)

            def call(method,path,status,data=None,key=server.TOKEN):
                client = http.client.HTTPConnection(*web.server_address,timeout=5)
                client.request(method,path,json.dumps(data) if data else None,{'Authorization':'Bearer '+key})
                response = client.getresponse()
                raw = response.read()
                client.close()
                self.assertEqual(response.status,status,raw[:100])
                return json.loads(raw) if response.getheader('Content-Type')=='application/json' else raw

            def match(a,b,x,y,status=201):
                return call('POST','/matches',status,dict(home=a,away=b,homeGoals=x,awayGoals=y))

            self.assertIn(b'PitchLedger',call('GET','/',200))
            for method,path in [('GET','/league'),('POST','/matches'),('DELETE','/matches/1'),('POST','/exports')]:
                call(method,path,401,key='invalid')
            call('POST','/exports',409)
            match('Green','GREEN',1,1,400)
            match('Green','Red',-1,0,400)
            match('Green','Red',True,0,400)
            first = match('Green','Red',2,0)['id']
            match('Red','Blue',1,1)
            match('Blue','Green',3,1)
            rows = call('GET','/league',200)['standings']
            self.assertEqual([(r['team'],r['points'],r['gd']) for r in rows],[('Blue',4,2),('Green',3,0),('Red',1,-2)])
            self.assertEqual(sum(r['gf'] for r in rows),sum(r['ga'] for r in rows))
            with server.connect() as db:
                self.assertEqual(server.table(db),rows)
            job=call('POST','/exports',202)['id']
            server.jobs.join()
            path='/exports/'+job
            call('GET',path,401,key='wrong')
            pdf=call('GET',path,200)
            self.assertTrue(pdf.startswith(b'%PDF-'))
            self.assertIn(b'%%EOF',pdf)
            call('DELETE','/matches/'+str(first),200)
            call('DELETE','/matches/'+str(first),404)
            self.assertEqual(len(call('GET','/league',200)['matches']),2)
            self.assertEqual(call('GET',path,200),pdf)
            call('GET','/exports/'+'0'*32,404)

if __name__=='__main__':
    unittest.main()
