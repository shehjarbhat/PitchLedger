"""PitchLedger. Single-operator local league dashboard."""
import os, json, sqlite3, secrets, threading, io, re, queue
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from reportlab.pdfgen.canvas import Canvas

DB = os.getenv('LEAGUE_DB', 'league.sqlite')
TOKEN = secrets.token_urlsafe(24)
jobs = queue.Queue(12)


def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    return db


def table(db):
    clubs = {}
    for match in db.execute('select * from matches order by id'):
        for side, other in [('home','away'), ('away','home')]:
            team = match[side]
            row = clubs.setdefault(team.lower(), dict(team=team, played=0, wins=0,
                draws=0, losses=0, gf=0, ga=0, gd=0, points=0))
            a, b = match[side+'Goals'], match[other+'Goals']
            row['played'] += 1
            row['gf'] += a
            row['ga'] += b
            row['gd'] += a-b
            row['wins' if a>b else 'losses' if a<b else 'draws'] += 1
            row['points'] += 3 if a>b else int(a==b)
    return sorted(clubs.values(), key=lambda r: (-r['points'], -r['gd'], -r['gf'], r['team'].lower()))


def render(rows):
    buf = io.BytesIO()
    pdf = Canvas(buf, pagesize=(595,842))
    pdf.setTitle('PitchLedger standings')
    for i, row in enumerate(rows):
        if i % 30 == 0:
            if i:
                pdf.showPage()
            pdf.setFillColorRGB(.05,.21,.19)
            pdf.rect(0,746,595,96,fill=1,stroke=0)
            pdf.setFillColorRGB(1,1,1)
            pdf.setFont('Helvetica-Bold',21)
            pdf.drawString(35,792,'PitchLedger  /  League standings')
            pdf.setFont('Helvetica',10)
            pdf.drawString(35,766,'Three points per win, one per draw  |  Page '+str(i//30+1))
            pdf.setFillColorRGB(.05,.21,.19)
            pdf.setFont('Courier-Bold',10)
            pdf.drawString(35,717,'Rank  Club                            P   W   D   L   GF   GA   GD  Pts')
        y = 692 - i%30*21
        pdf.setFont('Courier',10)
        pdf.drawString(35,y, f"{i+1:>4}  {row['team']:<29}" +
            ''.join(f"{row[k]:4}" for k in ('played','wins','draws','losses')) +
            ''.join(f"{row[k]:5}" for k in ('gf','ga','gd','points')))
    pdf.save()
    return buf.getvalue()


def worker():
    with connect() as db:
        while True:
            key, rows = jobs.get()
            try:
                content = render(rows)
                with db:
                    db.execute("update exports set state='ready', pdf=? where id=?", (content,key))
                    db.execute("delete from exports where state!='pending' and rowid not in (select rowid from exports order by rowid desc limit 25)")
            except Exception:
                with db:
                    db.execute("update exports set state='failed' where id=?", (key,))
            finally:
                jobs.task_done()


def start():
    with connect() as db:
        db.executescript("""
        create table if not exists matches(id integer primary key autoincrement,
          home text, away text, homeGoals integer, awayGoals integer);
        create table if not exists exports(id text primary key, state text, pdf blob);
        update exports set state='failed' where state='pending';
        """)
    threading.Thread(target=worker,daemon=True).start()


class API(BaseHTTPRequestHandler):
    def reply(self, status, value, mime='application/json'):
        raw = value if isinstance(value,bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def dispatch(self):
        if self.command=='GET' and self.path=='/':
            return self.reply(200,Path(__file__).with_name('index.html').read_bytes(),'text/html; charset=utf-8')
        if not secrets.compare_digest(self.headers.get('Authorization','').encode(), ('Bearer '+TOKEN).encode()):
            return self.reply(401,'Enter the access key shown in your terminal.')
        try:
            with connect() as db:
                return self.route(db)
        except (ValueError,TypeError,KeyError):
            return self.reply(400,'Use two different club names and whole scores from 0 to 99.')
        except sqlite3.Error:
            return self.reply(503,'Database unavailable. Please retry.')

    do_GET = do_POST = do_DELETE = dispatch

    def route(self, db):
        action = self.command, self.path
        if action == ('GET','/league'):
            db.execute('begin')
            return self.reply(200,dict(standings=table(db), matches=[dict(r) for r in db.execute('select * from matches order by id desc')]))
        if action == ('POST','/matches'):
            size = int(self.headers.get('Content-Length',0))
            if not 0 < size <= 2048:
                return self.reply(413,'Invalid request size.')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError
            names = [data[k] for k in ('home','away')]
            scores = [data[k] for k in ('homeGoals','awayGoals')]
            if not all(isinstance(n,str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&'-]{0,27}",n) for n in names):
                raise ValueError
            names = [' '.join(n.split()) for n in names]
            if names[0].lower()==names[1].lower() or not all(type(s)==int and 0<=s<=99 for s in scores):
                raise ValueError
            with db:
                mid = db.execute('insert into matches(home,away,homeGoals,awayGoals) values(?,?,?,?)',names+scores).lastrowid
            return self.reply(201,dict(id=mid))
        if self.command=='DELETE' and re.fullmatch('/matches/[0-9]{1,15}',self.path):
            with db:
                count = db.execute('delete from matches where id=?',(self.path.split('/')[-1],)).rowcount
            return self.reply(200 if count else 404,dict(deleted=count))
        if action == ('POST','/exports'):
            rows = table(db)
            if not rows:
                return self.reply(409,'Record a match first.')
            key = secrets.token_hex(16)
            with db:
                db.execute("insert into exports values(?,'pending',null)",(key,))
            try:
                jobs.put_nowait((key,rows))
            except queue.Full:
                with db:
                    db.execute('delete from exports where id=?',(key,))
                return self.reply(503,'Report queue busy.')
            return self.reply(202,dict(id=key))
        if self.command=='GET' and re.fullmatch('/exports/[a-f0-9]{32}',self.path):
            row = db.execute('select * from exports where id=?',(self.path.split('/')[-1],)).fetchone()
            if row:
                if row['state']=='ready':
                    return self.reply(200,row['pdf'],'application/pdf')
                return self.reply(202 if row['state']=='pending' else 500,row['state'])
        return self.reply(404,'Unknown record.')


if __name__=='__main__':
    start()
    server = ThreadingHTTPServer(('127.0.0.1',8765),API)
    print('Open http://127.0.0.1:8765 and enter this temporary access key:',TOKEN,flush=True)
    server.serve_forever()
