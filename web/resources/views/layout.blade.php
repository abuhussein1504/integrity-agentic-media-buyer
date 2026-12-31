<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Integrity Media Buyer</title>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;600&family=IBM+Plex+Sans+Arabic:wght@400;600&display=swap" rel="stylesheet">
<link href="{{ asset('panel.css') }}" rel="stylesheet">
</head>
<body>
<aside>
  <p class="brand">Integrity<br>Media Buyer</p>
  <nav>
    <a href="{{ route('chat') }}" @class(['on' => request()->routeIs('chat')])>Chat</a>
    @foreach (['clients','findings','reports','schedules','runs','files','activity'] as $s)
      <a href="{{ route('list', $s) }}" @class(['on' => request()->segment(1) === $s])>{{ ucfirst($s) }}</a>
    @endforeach
  </nav>
</aside>
<main>
  @if (session('error')) <div class="card alert">{{ session('error') }}</div> @endif
  @foreach ($errors->all() as $e) <div class="card alert">{{ $e }}</div> @endforeach
  @yield('content')
</main>
</body>
</html>
