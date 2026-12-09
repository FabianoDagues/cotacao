(()=>{
  'use strict';
  const $=id=>document.getElementById(id), dialog=$('barcode-camera'), video=$('camera-video'), preview=$('camera-preview'), status=$('camera-status'), choices=$('camera-codes'), file=$('camera-file'), torch=$('camera-torch'), input=$('product-search');
  if(!dialog||!input)return;
  let stream=null,timer=null,controller=null,epoch=0,light=false,starting=false,detector=null,lastServer=0,attempt=0;
  const canvas=document.createElement('canvas');
  // Desbloqueia o áudio no gesto do usuário (especialmente Safari/iOS).
  let audio=null;
  function armSound(){
    try{
      const Audio=window.AudioContext||window.webkitAudioContext;
      if(!Audio)return;
      if(!audio||audio.state==='closed')audio=new Audio();
      if(audio.state!=='running')audio.resume().catch(()=>{});
    }catch(e){/* O som é opcional e nunca impede a leitura. */}
  }
  function beep(){
    try{
      if(!audio||audio.state==='closed')return;
      const deadline=Date.now()+400;
      const play=()=>{
        if(audio.state!=='running'||Date.now()>deadline)return;
        try{
          const t=audio.currentTime, tone=audio.createOscillator(), volume=audio.createGain();
          tone.type='sine';tone.frequency.setValueAtTime(1450,t);
          volume.gain.setValueAtTime(0,t);volume.gain.linearRampToValueAtTime(.35,t+.008);
          volume.gain.setValueAtTime(.35,t+.085);volume.gain.linearRampToValueAtTime(0,t+.13);
          tone.connect(volume);volume.connect(audio.destination);
          tone.onended=()=>{tone.disconnect();volume.disconnect();};
          tone.start(t);tone.stop(t+.14);
        }catch(e){/* Não interfere na identificação do produto. */}
      };
      if(audio.state==='running')play();else audio.resume().then(play).catch(()=>{});
    }catch(e){/* Navegador sem áudio ou áudio bloqueado. */}
  }
  const say=text=>{status.textContent=text;};
  function stop(){epoch++;clearTimeout(timer);timer=null;if(controller)controller.abort();controller=null;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;video.srcObject=null;preview.hidden=true;torch.hidden=true;light=false;starting=false;detector=null;lastServer=0;attempt=0;$('camera-zoom').hidden=true;}
  function close(){stop();if(dialog.open)dialog.close();}
  function choose(code){if(!dialog.open)return;beep();try{navigator.vibrate?.(80);}catch(e){}close();input.dispatchEvent(new CustomEvent('barcode-read',{detail:code}));}
  function showChoices(codes){stop();choices.replaceChildren();choices.hidden=false;say('Mais de um código encontrado. Escolha o código correto ou leia novamente.');for(const code of codes){const button=document.createElement('button');button.type='button';button.textContent=code;button.onclick=()=>{armSound();choose(code);};choices.append(button);}}
  function resetChoices(){choices.replaceChildren();choices.hidden=true;}
  function frame(source,w,h,crop){
    // Guia central: preserva a resolução horizontal das barras e exclui a maior parte do fundo.
    const sw=crop?Math.floor(w*.96):w,sh=crop?Math.floor(h*.76):h;
    const scale=Math.min(1,2000/Math.max(sw,sh),Math.sqrt(2900000/(sw*sh)));canvas.width=Math.max(1,Math.floor(sw*scale));canvas.height=Math.max(1,Math.floor(sh*scale));
    const ctx=canvas.getContext('2d',{alpha:false});ctx.drawImage(source,Math.floor((w-sw)/2),Math.floor((h-sh)/2),sw,sh,0,0,canvas.width,canvas.height);
    return canvas;
  }
  async function jpeg(){
    for(const quality of [.91,.78,.60,.40]){const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',quality));if(blob&&blob.size<=900000)return blob;}
    return null;
  }
  async function localCodes(id){
    if(!detector)return [];
    try{return [...new Set((await detector.detect(canvas)).map(r=>r.rawValue).filter(v=>typeof v==='string'&&/^[\x21-\x7e]{1,80}$/.test(v)))];}catch(e){if(id===epoch)detector=null;return [];}
  }
  async function initDetector(id){
    try{if(!window.BarcodeDetector)return;const available=await window.BarcodeDetector.getSupportedFormats();const formats=['ean_13','ean_8','upc_a','upc_e','code_128','code_39','itf'].filter(f=>available.includes(f));if(id===epoch&&formats.length)detector=new window.BarcodeDetector({formats});}catch(e){}
  }
  async function decode(blob,id){
    if(id!==epoch||!dialog.open)return [];
    if(!blob)throw Error('Imagem muito grande. Tente novamente.');
    const abort=new AbortController();controller=abort;
    const timeout=setTimeout(()=>abort.abort(),8000);
    try{const response=await fetch('/admin/baixas/ler-camera',{method:'POST',body:blob,headers:{'Content-Type':'image/jpeg','Accept':'application/json'},signal:abort.signal,cache:'no-store',credentials:'same-origin'});
      if(response.status===403)throw Error('Sessão expirada ou sem permissão. Entre novamente no sistema.');
      if(response.status===429) return [];
      if(!response.ok)throw Error('Não foi possível analisar a imagem. Tente novamente ou use a busca manual.');
      const data=await response.json();return Array.isArray(data.codes)?data.codes:[];
    }catch(err){if(err.name==='AbortError'&&id===epoch)throw Error('A leitura demorou demais. Confira a conexão e tente novamente.');throw err;}
    finally{clearTimeout(timeout);if(controller===abort)controller=null;}
  }
  async function scan(id){
    if(id!==epoch||!dialog.open||!stream)return;
    try{
      if(video.readyState>=2&&video.videoWidth&&video.videoHeight){
        await frame(video,video.videoWidth,video.videoHeight,++attempt%3!==0);
        if(id!==epoch)return;
        let codes=await localCodes(id);
        if(id!==epoch)return;
        if(!codes.length&&(!detector||Date.now()-lastServer>900)){
          lastServer=Date.now();codes=await decode(await jpeg(),id);
        }
        if(id!==epoch||!dialog.open)return;
        if(codes.length>1){showChoices(codes);return;}
        if(codes.length===1){choose(codes[0]);return;}
        say('Mantenha todas as barras visíveis. Se estiver desfocado, afaste um pouco ou use o zoom.');
      }
      timer=setTimeout(()=>scan(id),detector?120:180);
    }catch(err){if(id!==epoch)return;stop();say(err.message||'Falha na leitura. Tente novamente.');}
  }
  async function start(){
    if(starting)return;stop();resetChoices();const id=epoch;starting=true;
    if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia){starting=false;say('A câmera ao vivo exige HTTPS e um navegador compatível. Você pode tirar uma foto ou digitar o código.');return;}
    say('Solicitando acesso à câmera…');
    try{
      const media=await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:{ideal:'environment'},width:{ideal:1920},height:{ideal:1080}}});
      if(id!==epoch||!dialog.open){media.getTracks().forEach(t=>t.stop());return;}
      stream=media;video.srcObject=media;preview.hidden=false;await video.play();if(id!==epoch)return;
      const track=media.getVideoTracks()[0];const caps=track?.getCapabilities?.()||{};
      if(caps.focusMode?.includes('continuous'))try{await track.applyConstraints({advanced:[{focusMode:'continuous'}]});}catch(e){}
      if(id!==epoch)return;
      const zoom=$('camera-zoom'), range=$('camera-zoom-range');
      if(caps.zoom&&caps.zoom.max>caps.zoom.min){range.min=caps.zoom.min;range.max=caps.zoom.max;range.step=caps.zoom.step||.1;range.value=track.getSettings().zoom||caps.zoom.min;zoom.hidden=false;}
      await initDetector(id);if(id!==epoch)return;
      torch.hidden=!caps.torch;torch.textContent='Lanterna';torch.setAttribute('aria-pressed','false');starting=false;say('Centralize as barras dentro da marcação.');scan(id);
    }catch(err){if(id!==epoch)return;stop();say(err.name==='NotAllowedError'?'Acesso à câmera negado. Libere a permissão no navegador ou use uma foto.':'Não foi possível abrir a câmera. Tente novamente ou use uma foto.');}
  }
  $('open-camera').onclick=()=>{if(!dialog.open){armSound();dialog.showModal();start();}};
  $('camera-close').onclick=close;
  dialog.addEventListener('cancel',e=>{e.preventDefault();close();});
  dialog.addEventListener('close',stop);
  $('camera-restart').onclick=()=>{armSound();start();};
  $('camera-zoom-range').onchange=async e=>{const track=stream?.getVideoTracks()[0];if(!track)return;try{await track.applyConstraints({advanced:[{zoom:Number(e.target.value)}]});}catch(err){say('Zoom indisponível neste aparelho.');}};
  torch.onclick=async()=>{const track=stream?.getVideoTracks()[0];if(!track)return;try{await track.applyConstraints({advanced:[{torch:!light}]});light=!light;torch.setAttribute('aria-pressed',String(light));torch.textContent=light?'Desligar lanterna':'Lanterna';}catch(e){say('Lanterna não disponível neste aparelho.');}};
  $('camera-photo').onclick=()=>{armSound();stop();resetChoices();say('Selecione ou fotografe um código de barras.');file.value='';file.click();};
  file.addEventListener('change',async()=>{
    const photo=file.files?.[0];if(!photo||!dialog.open)return;stop();resetChoices();const id=epoch;say('Analisando foto…');let url;
    try{if(photo.size>25_000_000)throw Error('Foto muito grande. Tire outra foto.');url=URL.createObjectURL(photo);const img=new Image();img.src=url;await img.decode();if(id!==epoch)return;
      await frame(img,img.naturalWidth,img.naturalHeight,false);await initDetector(id);if(id!==epoch)return;let codes=await localCodes(id);if(id!==epoch)return;if(!codes.length)codes=await decode(await jpeg(),id);if(id!==epoch||!dialog.open)return;
      if(codes.length===1)choose(codes[0]);else if(codes.length>1)showChoices(codes);else say('Código não encontrado na foto. Aproxime a câmera e tente novamente.');
    }catch(err){if(id===epoch)say(err.message||'Foto não reconhecida.');}finally{if(url)URL.revokeObjectURL(url);file.value='';}
  });
  window.addEventListener('pagehide',stop);
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&stream){stop();if(dialog.open)say('Câmera pausada. Toque em Ativar câmera para continuar.');}});
})();
