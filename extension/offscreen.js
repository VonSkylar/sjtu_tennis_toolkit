const DEFAULT_ALARM_MS=20000;
const audio=document.getElementById("alarm");
let stopTimer=null;
function stopPlayback() {
  if(stopTimer!==null) {clearTimeout(stopTimer);stopTimer=null;}
  audio.pause();audio.currentTime=0;
}
chrome.runtime.onMessage.addListener((message,_sender,respond)=>{
  if(message.target!=="audio") return;
  if(message.type==="AUDIO_START") {
    stopPlayback();
    const duration=Number(message.durationMs)>0?Number(message.durationMs):DEFAULT_ALARM_MS;
    audio.play().then(()=>{
      stopTimer=setTimeout(()=>{
        stopTimer=null;audio.pause();audio.currentTime=0;
        chrome.runtime.sendMessage({type:"ALARM_ENDED"}).catch(()=>{});
      },duration);
      respond({ok:true});
    }).catch(e=>{stopPlayback();respond({ok:false,error:e.message});});
    return true;
  }
  if(message.type==="AUDIO_STOP") {stopPlayback();respond({ok:true});}
});
